import { loadStyle, artwork, apply } from '../resources.js'
import faderBank from './fader-bank.js'
import masterAxis from './master-axis.js'
import installDemo from './slider-demo.js'
import Preview from './preview.js'
import Studio from './studio.js'
import RelationWindow from './relation-window.js'
import GachaAd from './gacha-ad.js'
import Filters from './filters.js'
import Ensemble from './ensemble.js'
import Desktop from './desktop.js'
import MixerDepth from './mixer-depth.js'

export default async function arrangeDesktop(data) {
    const growth = data.cultivation;
    for (const file of ['console.css','paper-faces.css','paper-palette.css','logo-inks.css']) {
      await loadStyle('/member-detail/mewtype/'+file);
    }
    const snack = document.querySelector('.art-page .snack-corner img');
    await (async (img, url) => {
      img.src = url;
      img.alt = '竹皮包着厚方羊羹，白纸签上并排写着巨羊二字，深色端面边缘留有一处浅缺';
      await img.decode();
    })(snack, new URL('/member-detail/mewtype/left-yokan-still-giant.svg',location.href).href);
    const channels=growth.stats.map((s,i)=>({
      ...s, label:data.stats[i].label, color:data.stats[i].color, levels:data.levelCurve[s.key]
    }));
    await apply(async ({drawing,master,sticker})=>{
      const numbers=document.querySelector('.art-page .numbers');
      const unit=document.createElement('div');unit.className='console-unit';
      const lid=document.createElement('div');lid.className='console-bridge';
      lid.innerHTML='<i class="fastener"></i>'+sticker+'<i class="grille"></i><i class="status"></i><i class="fastener"></i>';
      const bank=document.createElement('div');bank.className='console-bank';bank.innerHTML=drawing;
      const legend=document.createElement('div');legend.className='level-key';
      legend.innerHTML='<span><i class="tick-key"></i>计入特训</span>';
      lid.querySelector('.grille').before(legend);
      unit.append(lid,bank);
      document.querySelector('.art-page .cultivation')?.remove();
      numbers.replaceWith(unit);
      unit.insertAdjacentHTML('beforeend',master);
      await document.fonts.ready;
      await document.fonts.load('34px "ZCOOL KuaiLe"', '属性值');
    }, {drawing:faderBank(channels),master:masterAxis(channels,growth),sticker:await artwork('/member-detail/mewtype/stat-sticker.svg')});
    await apply(installDemo,channels);
    await loadStyle('/member-detail/mewtype/preview.css');
    await apply(Preview);
    await loadStyle('/member-detail/mewtype/studio.css');
    await apply(Studio);
    await loadStyle('/member-detail/mewtype/filters.css');
    await loadStyle('/member-detail/mewtype/trough.css');
    await loadStyle('/member-detail/mewtype/splitter.css');
    await loadStyle('/member-detail/mewtype/pink-window.css');
    await loadStyle('/member-detail/mewtype/relation-window.css');
    await apply(RelationWindow, String(data.id));
    await loadStyle('/member-detail/mewtype/gacha-ad.css');
    await apply(GachaAd);
    await loadStyle('/member-detail/mewtype/typography.css');
    await apply(() => document.fonts.ready);
    await apply(Filters, {skills:data.skills, liveNotes:data.liveNotes || {}});
    await loadStyle('/member-detail/mewtype/ensemble.css');
    await apply(Ensemble,new URL('/member-detail/mewtype/',location.href).href);
    await apply(Desktop, {
      shelfURL:new URL('/member-detail/mewtype/shelf.svg',location.href).href,
      maruArtwork:await artwork('/member-detail/mewtype/maru-edge.svg')
    });
    await loadStyle(new URL('/member-detail/mewtype/desktop.css',location.href).href);
    await loadStyle(new URL('/member-detail/mewtype/studio-depth.css',location.href).href);
    await loadStyle(new URL('/member-detail/mewtype/popup-depth.css',location.href).href);
    await apply(MixerDepth,channels);
    await loadStyle(new URL('/member-detail/mewtype/mixer-depth.css',location.href).href);
    await apply(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await apply(async () => {
      await document.fonts.ready;
      document.querySelector(".obs-preview").fitTitle();
    });
    return document.querySelector('#print');
};
