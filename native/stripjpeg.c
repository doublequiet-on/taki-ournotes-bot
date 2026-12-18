/* Optional CPython codec for the Linux backend. The only input is immutable
 * RGB from Pillow, never screenshot files or Pillow's internal pointers.
 * All buffers, libjpeg state and error handling stay local to a call. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <jpeglib.h>
#include <jerror.h>
#include <lz4.h>
#include <setjmp.h>

#define MAX_BLOCK_BYTES (3 * 1000000)
#define MAX_BLOCKS 1024
#define MAX_OUTPUT 10000000

static PyObject *pack(PyObject *self, PyObject *src) {
    (void)self;
    if (!PyBytes_CheckExact(src) || PyBytes_GET_SIZE(src) < 1 ||
        PyBytes_GET_SIZE(src) > MAX_BLOCK_BYTES) {
        return PyErr_Format(PyExc_ValueError, "Invalid RGB block");
    }
    int size = (int)PyBytes_GET_SIZE(src);
    int capacity = LZ4_compressBound(size);
    char *data = PyMem_Malloc(capacity);
    if (!data) return PyErr_NoMemory();

    const char *pixels = PyBytes_AS_STRING(src);
    int n;
    Py_BEGIN_ALLOW_THREADS
    n = LZ4_compress_default(pixels, data, size, capacity);
    Py_END_ALLOW_THREADS
    PyObject *out = n > 0 ? PyBytes_FromStringAndSize(data, n)
                          : PyErr_Format(PyExc_OSError, "Cannot compress RGB");
    PyMem_Free(data);
    return out;
}

static PyObject *unpack(PyObject *self, PyObject *args) {
    (void)self;
    PyObject *src;
    int size;
    if (!PyArg_ParseTuple(args, "Si", &src, &size)) return NULL;
    if (size < 1 || size > MAX_BLOCK_BYTES || PyBytes_GET_SIZE(src) > LZ4_compressBound(size)) {
        return PyErr_Format(PyExc_ValueError, "Invalid RGB block");
    }
    PyObject *raw = PyBytes_FromStringAndSize(NULL, size);
    if (!raw) return NULL;
    int n = LZ4_decompress_safe(PyBytes_AS_STRING(src), PyBytes_AS_STRING(raw),
                                (int)PyBytes_GET_SIZE(src), size);
    if (n != size) {
        Py_DECREF(raw);
        return PyErr_Format(PyExc_ValueError, "Incomplete RGB block");
    }
    return raw;
}

typedef struct {
    const char *data;
    int bytes, rows;
} Block;

typedef struct {
    struct jpeg_compress_struct jpg;  /* first, for callbacks */
    struct jpeg_error_mgr errors;
    struct jpeg_destination_mgr dst;
    jmp_buf escape;
    unsigned char *buffer, *rgb;
    size_t capacity, used;
    int measure;
} Writer;

enum { FAILED = 1, OVER_LIMIT = 2, NO_MEMORY = 3 };

static void failure(j_common_ptr c) {
    /* An allocation failure must not trigger the full-canvas retry. */
    longjmp(((Writer *)c)->escape, c->err->msg_code == JERR_OUT_OF_MEMORY ? NO_MEMORY : FAILED);
}

static void init_buffer(j_compress_ptr c) {
    Writer *w = (Writer *)c;
    w->dst.next_output_byte = w->buffer;
    w->dst.free_in_buffer = w->capacity;
}

static boolean full(j_compress_ptr c) {
    Writer *w = (Writer *)c;
    if (!w->measure) longjmp(w->escape, OVER_LIMIT);
    /* Scaling needs the final size, not the bytes of a losing profile. */
    w->used += w->capacity;
    init_buffer(c);
    return TRUE;
}

static void finish(j_compress_ptr c) {
    Writer *w = (Writer *)c;
    w->used += w->capacity - w->dst.free_in_buffer;
}

/* One continuous JPEG stream. Replaying independent LZ4 blocks never
 * resets the predictors, even when a block ends between MCU rows. */
static int write_rows(Writer *w, const Block *blocks, int count, int width, int height, int q, int sub) {
    j_compress_ptr c = &w->jpg;
    jpeg_create_compress(c);
    w->dst.init_destination = init_buffer;
    w->dst.empty_output_buffer = full;
    w->dst.term_destination = finish;
    c->dest = &w->dst;
    c->image_width = width;
    c->image_height = height;
    c->input_components = 3;
    c->in_color_space = JCS_RGB;
    jpeg_set_defaults(c);
    jpeg_set_quality(c, q, TRUE);
    c->comp_info[0].h_samp_factor = c->comp_info[0].v_samp_factor = sub ? 2 : 1;
    jpeg_start_compress(c, TRUE);
    for (int i = 0; i < count; i++) {
        int n = blocks[i].rows * width * 3;
        if (LZ4_decompress_safe(blocks[i].data, (char *)w->rgb, blocks[i].bytes, n) != n) {
            return FAILED;
        }
        for (int j = 0; j < blocks[i].rows; j++) {
            JSAMPROW row = w->rgb + j * width * 3;
            if (jpeg_write_scanlines(c, &row, 1) != 1) return FAILED;
        }
    }
    jpeg_finish_compress(c);
    return w->used >= w->capacity ? OVER_LIMIT : 0;
}

/* Keep the error target alive until libjpeg has released its allocations. */
static int encode(Writer *w, const Block *blocks, int count, int width, int height, int q, int sub) {
    volatile int destroying = 0;
    int status;
    w->jpg.err = jpeg_std_error(&w->errors);
    w->jpg.err->error_exit = failure;
    switch (setjmp(w->escape)) {
        case FAILED: status = FAILED; break;
        case NO_MEMORY: status = NO_MEMORY; break;
        case OVER_LIMIT: status = OVER_LIMIT; break;
        default: status = write_rows(w, blocks, count, width, height, q, sub);
    }
    if (!destroying) {
        destroying = 1;
        jpeg_destroy_compress(&w->jpg);
    }
    return status;
}

static PyObject *jpeg(PyObject *self, PyObject *args) {
    (void)self;
    PyObject *parts;
    int width, height, q, sub, limit, measure;
    if (!PyArg_ParseTuple(args, "O!iiiiip", &PyTuple_Type, &parts, &width, &height,
                          &q, &sub, &limit, &measure)) return NULL;
    Py_ssize_t count = PyTuple_GET_SIZE(parts);
    if (width < 1 || width > 49152 || height < 1 || height > 49152 ||
        (int64_t)width * height > 128000000 || count < 1 || count > MAX_BLOCKS ||
        q < 1 || q > 100 || (sub != 0 && sub != 2) || limit < 1 || limit > MAX_OUTPUT) {
        return PyErr_Format(PyExc_ValueError, "Invalid strip JPEG arguments");
    }
    /* The immutable input tuple keeps the byte strings alive without the GIL. */
    int left = height, longest = 0;
    Block blocks[MAX_BLOCKS];
    for (int i = 0; i < count; i++) {
        PyObject *part = PyTuple_GET_ITEM(parts, i);
        PyObject *data;
        int rows;
        if (!PyTuple_CheckExact(part)) return PyErr_Format(PyExc_TypeError, "Expected (rows, bytes)");
        if (!PyArg_ParseTuple(part, "iS", &rows, &data)) return NULL;
        if (rows < 1 || rows > left || rows > MAX_BLOCK_BYTES / (width * 3) ||
            PyBytes_GET_SIZE(data) > LZ4_compressBound(rows * width * 3)) {
            return PyErr_Format(PyExc_ValueError, "Invalid RGB block size");
        }
        left -= rows;
        if (rows > longest) longest = rows;
        blocks[i] = (Block){PyBytes_AS_STRING(data), (int)PyBytes_GET_SIZE(data), rows};
    }
    if (left) return PyErr_Format(PyExc_ValueError, "Incomplete RGB blocks");

    Writer w = {0};
    w.capacity = (size_t)limit + 1;  /* a JPEG exactly at the cap fits */
    w.measure = measure;
    w.buffer = PyMem_Malloc(w.capacity);
    w.rgb = PyMem_Malloc(longest * width * 3);
    if (!w.buffer || !w.rgb) {
        PyMem_Free(w.buffer);
        PyMem_Free(w.rgb);
        return PyErr_NoMemory();
    }
    int status;
    Py_BEGIN_ALLOW_THREADS
    status = encode(&w, blocks, (int)count, width, height, q, sub);
    Py_END_ALLOW_THREADS
    PyMem_Free(w.rgb);
    PyObject *result;
    if (status == NO_MEMORY) {
        result = PyErr_NoMemory();
    } else if (status == FAILED) {
        result = PyErr_Format(PyExc_OSError, "Strip JPEG encoding failed");
    } else if (status == OVER_LIMIT) {
        result = measure ? PyLong_FromSize_t(w.used) : Py_NewRef(Py_None);
    } else {
        result = PyBytes_FromStringAndSize((char *)w.buffer, (Py_ssize_t)w.used);
    }
    PyMem_Free(w.buffer);
    return result;
}

static PyMethodDef methods[] = {
    {"pack", pack, METH_O, "Compress one RGB block."},
    {"unpack", unpack, METH_VARARGS, "Restore a block, checking its exact length."},
    {"jpeg", jpeg, METH_VARARGS, "Return bytes, or the measured size/None on overflow."},
    {NULL}
};

static struct PyModuleDef codec = {
    PyModuleDef_HEAD_INIT,
    .m_name = "_taki_stripjpeg",
    .m_size = -1,
    .m_methods = methods,
};

PyMODINIT_FUNC PyInit__taki_stripjpeg(void) {
    PyObject *module = PyModule_Create(&codec);
    if (!module) return NULL;
    if (PyModule_AddIntConstant(module, "MAX_OUTPUT", MAX_OUTPUT) < 0 ||
        PyModule_AddIntConstant(module, "MAX_BLOCKS", MAX_BLOCKS) < 0 ||
        PyModule_AddIntConstant(module, "MAX_BLOCK_PIXELS", MAX_BLOCK_BYTES / 3) < 0) {
        Py_DECREF(module);
        return NULL;
    }
    return module;
}
