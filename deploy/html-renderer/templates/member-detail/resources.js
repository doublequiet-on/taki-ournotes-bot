// The original template runs these stages after the initial layout.
export const apply = (stage, input) => stage(input);
function load(node) {
  return new Promise((resolve, reject) => {
    node.onload = resolve;
    node.onerror = () => reject(new Error('Member detail resource failed to load'));
    document.head.append(node);
  });
}
export const loadStyle = href => load(Object.assign(document.createElement('link'), {rel:'stylesheet',href}));
export const loadScript = src => load(Object.assign(document.createElement('script'), {src}));
export async function artwork(path) {
  const response = await fetch(path);
  if (!response.ok) throw Error('Member detail artwork unavailable');
  return response.text();
}
