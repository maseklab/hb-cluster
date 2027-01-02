// ==============================================================================
// HB CLUSTER MANAGER - SPA FRONTEND LOGIC (app.js)
// ==============================================================================

const { createApp } = Vue;
// Sekce Nastavení – JEDINÝ seznam (používá setSettingsSection i obnova sekce po načtení stavu v fetchState)
const SETTINGS_SECTIONS = ['general', 'appearance', 'video', 'prep', 'smb', 'binaries', 'security', 'about'];
// Barevná témata (2.19.0-dev.2): stejné názvy jako UI_THEMES v Manageru, barvy jsou ve web/themes.js
const UI_THEMES = ['dark', 'light', 'oled', 'graphite', 'contrast'];
const PAGE_WIDTHS = ['normal', 'wide', 'full'];                       // šířka stránky (2.20.0-dev.20), stejně jako UI_PAGE_WIDTHS v Manageru

// Rozšířené možnosti v Nastavení (2.17.0-dev.11, bod 8.48): stránka → [klíč = data-adv v index.html, název volby, liší se od
// výchozí?]. Bez zapnutých rozšířených možností stránka řekne, kolik jich je a které jsou změněné.
const SET_ADV = {
  general: [
    ['sqflow', 'set_sq_flow_title', v => v.setS.smart_queue_flow === false],
    ['sq4k', 'set_sq_4k_title', v => Number(v.setS.smart_queue_4k_h ?? 24) !== 24],
    ['tune', 'set_tune_title', v => v.setS.tune_new_workers === false]
  ],
  appearance: [
    ['logo', 'set_logo_motion', v => v.logoMotion !== 'on'],
    ['telem', 'set_cpu_source_lbl', v => (v.setS.worker_cpu_source || 'both') !== 'both'],
    ['telem', 'set_ram_source_lbl', v => (v.setS.worker_ram_source || 'both') !== 'both'],
    ['telem', 'set_ram_format_lbl', v => (v.setS.ram_format || 'gb_ratio') !== 'gb_ratio']
  ],
  video: [                                   // co nastavuje zvolený profil (Doporučeno / Přesně jako HandBrake), není změna
    ['cleansubs', 'set_cleansubs_title', v => Boolean(v.setS.auto_clean_empty_subs) !== v.setProfile.auto_clean_empty_subs],
    ['forced', 'set_forced_title', v => Boolean(v.setS.auto_extract_forced_subs) !== v.setProfile.auto_extract_forced_subs],
    ['burn', 'set_burn_title', v => (v.setS.burn_in_subs || 'respect') !== 'respect'],
    ['ineff_names', 'set_ineff_names', v => (v.setS.ineffective_action || 'none') !== 'none' && (v.setS.ineffective_prefix !== '[HIGHER_BITRATE]_' || v.setS.ineffective_subfolder !== '_HIGHER_BITRATE_THAN_SOURCE')],
    ['gapfill', 'set_gap_title', v => (v.setS.audio_gap_fill !== false) !== v.setProfile.audio_gap_fill],
    ['mkvstats', 'set_mkv_stats_title', v => Boolean(v.setS.write_mkv_stats) !== v.setProfile.write_mkv_stats],
    ['enctags', 'set_enctags_title', v => v.setS.write_encoding_tags === false],
    ['gpuhw', 'set_gpu_hwdec_title', v => v.setS.gpu_hw_decode === false],
    ['qsvlp', 'set_qsv_lp_title', v => v.setS.qsv_low_power === false]
  ],
  prep: [
    ['ac3br', 'set_prep_ac3_br2', v => v.prepAc3Br2 !== '320'],
    ['ac3br', 'set_prep_ac3_br', v => v.prepAc3Br !== '448'],
    ['ac3br', 'set_prep_ac3_dts', v => v.prepRules.ac3_dts === false],
    ['ac3br', 'set_prep_ac3_reuse', v => v.prepRules.ac3_reuse === false],
    ['aorder', 'set_prep_aorder_title', v => (v.prepRules.audio_order || 'quality') !== 'quality'],
    ['suborder', 'set_prep_suborder_title', v => v.prepRules.sub_order === false],
    ['scope', 'set_prep_scope_title', v => (v.prepRules.scope || 'hbc_user') !== 'hbc_user'],
    ['ptab', 'set_ptab_title', v => v.ppDefaultSel === 'auto' && v.prepTableEdited],
    ['grain', 'set_gr_title', v => v.ppDefaultSel === 'auto' && (v.setS.prep_grain === false || !v.prepGrainIsDefault)],
    ['years', 'set_years_title', v => v.ppDefaultSel === 'auto' && (v.prepYears.analog_until !== PREP_YEARS_DEFAULT.analog_until || v.prepYears.verify_until !== PREP_YEARS_DEFAULT.verify_until)],
    ['folder_tpl', 'set_prep_folder_tpl', v => (v.setS.prep_folder_tpl || '{title} ({year})') !== '{title} ({year})'],
    ['ep_tpl', 'set_prep_ep_tpl', v => (v.setS.prep_episode_tpl || v.prepEpisodeTplDefault) !== v.prepEpisodeTplDefault],
    ['series_year', 'set_prep_series_year', v => Boolean(v.setS.prep_series_year)],
    ['bcheck', 'set_prep_bcheck_title', v => (v.setS.prep_bonus_check || 'off') !== 'off'],
    ['bpreset', 'set_prep_bpreset_title', v => (v.setS.prep_bonus_preset || 'digital') !== 'digital'],
    ['sextras', 'set_prep_ser_extras', v => (v.setS.prep_series_extras || 'folder') !== 'folder'],
    ['short', 'set_prep_short_title', v => (Number(v.setS.prep_short_s) || 120) !== 120],
    ['interlace', 'pp_interlace_title', v => v.videoProfile !== 'handbrake' && v.setS.prep_interlace_auto === false],
    ['deint', 'ed_flt_deint', v => { const c = v.deintCfg(); return c.filter !== 'bwdif' || c.preset !== 'default' || c.comb !== 'default'; }],
    ['where', 'set_prep_where_title', v => (v.setS.prep_scan_where || 'auto') !== 'auto'],
    ['parallel', 'prep_parallel_lbl', v => (Number(v.setS.prep_scan_parallel) || 2) !== 2],
    ['frames', 'set_frames_title', v => (Number(v.setS.prep_frames_cache_mb) || 500) !== 500],
    ['clean', 'set_prep_clean_title', v => v.setS.prep_auto_clean === false || (Number(v.setS.prep_auto_clean_days) || 7) !== 7],
    ['edclose', 'set_prep_ed_close_title', v => (v.setS.prep_ed_close || 'ask') !== 'ask']
  ],
  smb: [
    ['nas_low', 'set_nas_low_short', v => Number(v.setS.nas_low_pct ?? 2) !== 2],
    ['guard_cont', 'set_guard_cont_title', v => v.setS.continue_encoding_on_disk_full === false],
    ['hand_over', 'set_hand_title', v => v.setS.hand_over === false]
  ],
  binaries: [['toolset_hand', 'set_manual_upload_adv', () => false]],
  security: [['secnames', 'sec_names_title', v => v.secNames.allowed.length > 0], ['secnet', 'sec_card_network', v => Boolean(v.secInfo.home_bypass || v.secInfo.behind_proxy || v.secInfo.public_stats === false)]]
};
// Živé logy: řádek průběhu převodu, kopírování, Pre-Muxu… („51.0% (8.0 fps, …)“, „20.1 % (409 MB/s)“) – stejný vzor jako
// manager_core.LOG_PROGRESS_RE (hlídá t87); LOGS_PAGE = kolik nejnovějších řádků se vykreslí najednou
const LOG_PROGRESS_RE = /\d ?% \([\d.,]+ (?:fps|MB\/s)/;
const LOGS_PAGE = 2000;
const RUNNING_STATES = ['IN_PROGRESS', 'STAGING', 'PREMUX', 'COPYING'];
// Úlohy, které jde ve Frontě upravit (job_editor.EDITABLE_JOB_STATUSES); od 2.16.0-dev.31 i zastavené a chybné
const JOB_EDITABLE_STATES = ['WAITING', 'PAUSED', 'CANCELLED', 'ERROR'];
// Výběr zdrojů: jak dlouho čekat na obsah složky (2.16.0-dev.31; NAS po delší nečinnosti probouzí disky)
const PREP_BROWSE_WAIT_S = 120;
// Bubliny workerů v hlavičce (2.15.0-dev.9): za jménem pevná rezerva na ikony stavu (dvě ikony a počet „2×“).
// Stav šířku bubliny nemění – bubliny nepřeskakují mezi hlavičkou a postranním panelem.
const BUBBLE_ICON_RESERVE_PX = 58;

// Vektorové glyfy pro faviconu (jednotky: box 100×140, inkoust vždy přesně y = 10…130 -> střed y = 70).
// Díky tomu je číslo geometricky přesně vystředěné (stejná mezera nahoře i dole) bez ohledu na fonty prohlížeče.
const FAV_GLYPHS = {
  '0': { x0: 12, x1: 88, d: 'M50 10 C80 10 88 38 88 70 C88 102 80 130 50 130 C20 130 12 102 12 70 C12 38 20 10 50 10 Z' },
  '1': { x0: 28, x1: 58, d: 'M28 34 L58 10 L58 130' },
  '2': { x0: 14, x1: 88, d: 'M16 38 C18 20 32 10 50 10 C70 10 86 22 86 42 C86 64 66 80 14 130 L88 130' },
  '3': { x0: 12, x1: 88, d: 'M16 28 C22 16 34 10 50 10 C70 10 84 22 84 38 C84 56 68 68 46 68 C70 68 88 80 88 100 C88 120 70 130 50 130 C32 130 18 122 12 110' },
  '4': { x0: 10, x1: 90, d: 'M66 130 L66 10 L10 96 L90 96' },
  '5': { x0: 12, x1: 88, d: 'M84 10 L24 10 L18 64 C28 56 38 54 50 54 C72 54 88 70 88 92 C88 116 70 130 48 130 C32 130 18 122 12 112' },
  '6': { x0: 12, x1: 88, d: 'M78 18 C70 12 60 10 52 10 C26 10 12 36 12 76 C12 110 28 130 52 130 C74 130 88 114 88 92 C88 70 72 56 52 56 C34 56 18 66 12 82' },
  '7': { x0: 12, x1: 88, d: 'M12 10 L88 10 L40 130' },
  '8': { x0: 12, x1: 88, d: 'M50 68 C30 68 18 56 18 40 C18 22 32 10 50 10 C68 10 82 22 82 40 C82 56 70 68 50 68 C28 68 12 82 12 100 C12 118 28 130 50 130 C72 130 88 118 88 100 C88 82 72 68 50 68 Z' },
  '9': { x0: 12, x1: 88, d: 'M22 122 C30 128 40 130 48 130 C74 130 88 104 88 64 C88 30 72 10 48 10 C26 10 12 26 12 48 C12 70 28 84 48 84 C66 84 82 74 88 58' },
  '!': { x0: 50, x1: 50, d: 'M50 10 L50 90 M50 130 L50 130.01' }
};

// Symetrická ležatá osmička (Bernoulliho lemniskáta) vystředěná přesně v (cx, cy).
function favLemniscatePath(cx, cy, halfW, halfH, n = 72) {
  let d = '';
  for (let i = 0; i <= n; i++) {
    const t = (2 * Math.PI * i) / n;
    const s = Math.sin(t), c = Math.cos(t), den = 1 + s * s;
    const x = cx + (c / den) * halfW;
    const y = cy + ((s * c / den) / 0.353553) * halfH;
    d += (i === 0 ? 'M' : 'L') + x.toFixed(2) + ' ' + y.toFixed(2) + ' ';
  }
  return d + 'Z';
}

// Vykreslí řetězec vektorových glyfů přesně vystředěný kolem (128, 128) s výškou inkoustu inkH px.
function favGlyphRow(txt, inkH, sw, gapPx, fill, scaleX = 1.0) {
  const k = inkH / (120 + sw);
  const kx = k * scaleX;
  const glyphs = [...String(txt)].map(ch => FAV_GLYPHS[ch]).filter(Boolean);
  if (!glyphs.length) return '';
  const widths = glyphs.map(g => (g.x1 - g.x0 + sw) * kx);
  const total = widths.reduce((a, b) => a + b, 0) + gapPx * (glyphs.length - 1);
  let left = 128 - total / 2;
  let out = '';
  glyphs.forEach((g, i) => {
    const tx = left + (sw / 2 - g.x0) * kx;
    const ty = 128 - 70 * k;
    const tr = `translate(${tx.toFixed(3)} ${ty.toFixed(3)}) scale(${kx.toFixed(5)} ${k.toFixed(5)})`;
    out += `<path transform="${tr}" d="${g.d}" fill="none" stroke="rgba(0,0,0,0.42)" stroke-width="${sw + 10}" stroke-linecap="round" stroke-linejoin="round"/>`;
    out += `<path transform="${tr}" d="${g.d}" fill="none" stroke="${fill}" stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round"/>`;
    left += widths[i] + gapPx;
  });
  return out;
}

// Na čem úloha pojede (2.14) – pořadí a názvy jako v katalogu kodérů workers/hb_encoders.py (DEVICE_LABELS)
const HB_GPU_DEVICES = ['nvidia', 'intel', 'amd'];
const HB_ENC_DEVICE_ORDER = ['cpu', 'gpu', 'nvidia', 'intel', 'amd', 'mf', 'apple'];
const HB_ENC_DEVICE_LABELS = { cpu: 'CPU', nvidia: 'NVIDIA', intel: 'Intel', amd: 'AMD', mf: 'MediaFoundation', apple: 'Apple' };
// Nové úlohy (2.16, BETA): stavy zdroje, kdy se ještě načítá (prep.py ACTIVE_STATUSES)
const PREP_ACTIVE = ['waiting', 'reading', 'scan_wait', 'scanning'];
// Tabulka „Který preset kdy“ (2.16.0-dev.9) – stejné výchozí hodnoty jako prep_rules.DEFAULT_PRESET_TABLE / DEFAULT_YEAR_RULES
const PREP_TABLE_RES = ['4k', '1080p', 'sd'];
const PREP_TABLE_KINDS = ['analog', 'digital', 'unknown'];
const PREP_TABLE_DEFAULT = {
  '4k': { analog: 'hbc:4K Analog', digital: 'hbc:4K Digital', unknown: 'manual' },
  '1080p': { analog: 'hbc:1080p Analog', digital: 'hbc:1080p Digital', unknown: 'manual' },
  sd: { analog: 'hbc:SD Analog', digital: 'hbc:SD Digital', unknown: 'manual' }
};
const PREP_YEARS_DEFAULT = { analog_until: 2001, verify_until: 2012 };
// Druh obrazu podle změřeného zrna (2.20.0-dev.1): horní hranice prvních čtyř stupňů, druh obrazu a změna RF – jako prep_rules.DEFAULT_GRAIN_RULES
const PREP_GRAIN_DEFAULT = { max: [0.5, 1, 1.8, 3], kind: ['digital', 'year', 'analog', 'analog', 'analog'], rf: [0, 0, 0, 0, 0] };
// Presety HB Clusteru, které mají podobu H.265 i AV1 (2.16.0-dev.23): přepínač kodeku v tabulce mění jen je
const PREP_CODEC_RE = /^hbc:(AV1 )?(4K|1080p|SD) (Analog|Digital)( Original Grain)?$/;
function prepCodecPreset(key, codec, grain) {
  const m = PREP_CODEC_RE.exec(String(key || ''));
  if (!m) return key;
  const g = m[3] === 'Analog' && codec === 'av1' && (grain || (m[4] ? 'original' : 'player')) === 'original';
  return 'hbc:' + (codec === 'av1' ? 'AV1 ' : '') + m[2] + ' ' + m[3] + (g ? ' Original Grain' : '');
}
// S10 (2.16.0-dev.16, REV-R2): Příprava se stovkami zdrojů – řazení jedním připraveným porovnávačem (stejné výsledky jako
// localeCompare s týmiž volbami) a text pro hledání normalizovaný jen jednou pro stejný obsah (dřív při každém znaku)
const PREP_COLLATOR = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
const PREP_HAY_CACHE = new Map();
const PREP_Q_DEBOUNCE_MS = 150;
// Nové úlohy (2.16.0-dev.4): jazyky pro pravidla stop (ISO 639-2/T jako HandBrake; und = nezjištěný) a jejich názvy
const PREP_LANG_NAMES = {
  cs: {
    ara: 'arabština', bul: 'bulharština', cat: 'katalánština', ces: 'čeština', dan: 'dánština', deu: 'němčina',
    ell: 'řečtina', eng: 'angličtina', est: 'estonština', eus: 'baskičtina', fas: 'perština', fin: 'finština',
    fra: 'francouzština', glg: 'galicijština', heb: 'hebrejština', hin: 'hindština', hrv: 'chorvatština', hun: 'maďarština',
    ind: 'indonéština', isl: 'islandština', ita: 'italština', jpn: 'japonština', kor: 'korejština', lav: 'lotyština',
    lit: 'litevština', msa: 'malajština', nld: 'nizozemština', nor: 'norština', pol: 'polština', por: 'portugalština',
    ron: 'rumunština', rus: 'ruština', slk: 'slovenština', slv: 'slovinština', spa: 'španělština', srp: 'srbština',
    swe: 'švédština', tam: 'tamilština', tel: 'telugština', tha: 'thajština', tur: 'turečtina', ukr: 'ukrajinština',
    vie: 'vietnamština', zho: 'čínština', und: 'bez uvedeného jazyka'
  },
  en: {
    ara: 'Arabic', bul: 'Bulgarian', cat: 'Catalan', ces: 'Czech', dan: 'Danish', deu: 'German', ell: 'Greek',
    eng: 'English', est: 'Estonian', eus: 'Basque', fas: 'Persian', fin: 'Finnish', fra: 'French', glg: 'Galician',
    heb: 'Hebrew', hin: 'Hindi', hrv: 'Croatian', hun: 'Hungarian', ind: 'Indonesian', isl: 'Icelandic', ita: 'Italian',
    jpn: 'Japanese', kor: 'Korean', lav: 'Latvian', lit: 'Lithuanian', msa: 'Malay', nld: 'Dutch', nor: 'Norwegian',
    pol: 'Polish', por: 'Portuguese', ron: 'Romanian', rus: 'Russian', slk: 'Slovak', slv: 'Slovenian', spa: 'Spanish',
    srp: 'Serbian', swe: 'Swedish', tam: 'Tamil', tel: 'Telugu', tha: 'Thai', tur: 'Turkish', ukr: 'Ukrainian',
    vie: 'Vietnamese', zho: 'Chinese', und: 'no language given'
  }
};
const PREP_LANG_CODES = Object.keys(PREP_LANG_NAMES.en);
// jazyk prohlížeče (dvě písmena) → jazyk stopy; jazyky prohlížeče jsou ve výběru první (průvodce, 2.16.0-dev.24)
const PREP_LANG_2 = {
  ar: 'ara', bg: 'bul', ca: 'cat', cs: 'ces', da: 'dan', de: 'deu', el: 'ell', en: 'eng', et: 'est', eu: 'eus', fa: 'fas',
  fi: 'fin', fr: 'fra', gl: 'glg', he: 'heb', hi: 'hin', hr: 'hrv', hu: 'hun', id: 'ind', it: 'ita', ja: 'jpn', ko: 'kor',
  lv: 'lav', lt: 'lit', ms: 'msa', nl: 'nld', no: 'nor', nb: 'nor', nn: 'nor', pl: 'pol', pt: 'por', ro: 'ron', ru: 'rus',
  sk: 'slk', sl: 'slv', es: 'spa', sr: 'srp', sv: 'swe', ta: 'tam', te: 'tel', th: 'tha', tr: 'tur', uk: 'ukr', vi: 'vie',
  zh: 'zho', is: 'isl'
};
// Okno presetu: změna těchto pravidel se nabídne i ostatním presetům (stejně job_editor.SHARED_RULE_KEYS)
const PPX_SHARED = ['langs', 'others', 'audio_order'];
// Editor (2.16.0-dev.4): změna proti presetu (klíče presetu HandBrake z presets.modified_keys) → záložka editoru (tečka)
const ED_MOD_TAB = {
  PictureWidth: 'dimensions', PictureHeight: 'dimensions', PictureCropMode: 'dimensions', PictureKeepRatio: 'dimensions',
  PictureAllowUpscaling: 'dimensions', PictureUseMaximumSize: 'dimensions', PicturePAR: 'dimensions', PicturePadMode: 'dimensions',
  PictureColorspacePreset: 'filters', PictureChromaSmoothPreset: 'filters', PictureDeblockPreset: 'filters',
  PictureSharpenFilter: 'filters', PictureDeinterlaceFilter: 'filters', PictureDetelecine: 'filters',
  PictureDenoiseFilter: 'filters', VideoGrayScale: 'filters',
  VideoEncoder: 'video', VideoQualityType: 'video', VideoQualitySlider: 'video', VideoAvgBitrate: 'video', VideoPreset: 'video',
  VideoTune: 'video', VideoProfile: 'video', VideoLevel: 'video', VideoOptionExtra: 'video', VideoFramerate: 'video',
  VideoFramerateMode: 'video', ChapterMarkers: 'chapters', FileFormat: 'summary', Optimize: 'summary', AlignAVStart: 'summary'
};
// Editor úlohy (2.16.0-dev.3): limity rozlišení jako HandBrake GUI a nabídka snímkových frekvencí
const ED_RES_LIMITS = [
  { key: '4320p', w: 7680, h: 4320, label: '4320p 8K' }, { key: '2160p', w: 3840, h: 2160, label: '2160p 4K' },
  { key: '1440p', w: 2560, h: 1440, label: '1440p 2.5K' }, { key: '1080p', w: 1920, h: 1080, label: '1080p HD' },
  { key: '720p', w: 1280, h: 720, label: '720p HD' }, { key: '576p', w: 720, h: 576, label: '576p PAL SD' },
  { key: '480p', w: 720, h: 480, label: '480p NTSC SD' }
];
const ED_FPS = [5, 10, 12, 15, 20, 23.976, 24, 25, 29.97, 30, 48, 50, 59.94, 60, 72, 75, 90, 100, 120];
const PREP_CODEC_NAMES = { h264: 'H.264', hevc: 'HEVC', h265: 'HEVC', mpeg2video: 'MPEG-2', mpeg2: 'MPEG-2', mpeg1video: 'MPEG-1', mpeg1: 'MPEG-1',
  vc1: 'VC-1', av1: 'AV1', vp9: 'VP9', vp8: 'VP8', mvc: 'MVC', mpeg4: 'MPEG-4', prores: 'ProRes' };
// Loga výrobců: skutečný obrys cesty v SVG_ICONS (nápisy Intel / AMD / Arm mají ve čtverci 24×24 hodně prázdna).
// Změří se jednou v prohlížeči, takže sedí i na logo, které někdo vymění; když měření selže, bere se celý čtverec.
const _brandLogoBoxes = {};
function brandLogoBox(key) {
  if (Object.prototype.hasOwnProperty.call(_brandLogoBoxes, key)) return _brandLogoBoxes[key];
  let box = null;
  try {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('style', 'position:absolute;left:-9999px;top:0;width:24px;height:24px;visibility:hidden;pointer-events:none');
    svg.innerHTML = SVG_ICONS[key] || '';
    document.body.appendChild(svg);
    const r = svg.getBBox();
    svg.remove();
    if (r && r.width > 0.5 && r.height > 0.5) box = { x: r.x, y: r.y, w: r.width, h: r.height };
  } catch (e) {
    box = null;
  }
  _brandLogoBoxes[key] = box;
  return box;
}

// Volitelná loga výrobců na kartě workeru (štítky Procesor / Grafika): 'brand-intel', 'brand-amd', 'brand-nvidia', 'brand-arm'.
// Vložte cestu SVG o rozměru 24×24 s fill="currentColor" stroke="none" (stejně jako 'windows'); bez nich štítek ukáže jen název.
const ED_SORT = {};          // 2.16.0-dev.8: Sortable pro pořadí stop v editoru (mimo reaktivní data)
// Kolik karet fronty a filmů v Přípravě se kreslí, než se uživatel posune níž (2.20.0-dev.5); na telefonu méně, karta je tam přes půl obrazovky.
// Při otevření stránky jen to, co je vidět, zbytek hned potom (2.20.0-dev.18).
const LIST_PHONE = window.innerWidth < 768, LIST_FIRST = LIST_PHONE ? 12 : 40, LIST_BOOT = Math.min(LIST_FIRST, Math.ceil(window.innerHeight / (LIST_PHONE ? 180 : 80)) + 1);
// 2.16.0-dev.15 (P2): Sortable fronty také mimo reaktivní data (Vue by ho obalil do Proxy – jako u editoru stop)
const QUEUE_SORT = { s: null };
// Vážné důvody ke kontrole úlohy Přípravy (jako prep.HARD_REVIEW): takovou úlohu „Přesto do fronty“ neodešle (R13)
const PREP_HARD_REVIEW = ['no_preset', 'prefill_failed', 'cuts', 'no_titles'];
// 2.16.0-dev.17 (N3): rozsah posuvníku RF v okénku lišty výběru a detailu (číslo jde zapsat i mimo něj, 0–51)
const RF_POP_MIN = 10, RF_POP_MAX = 30;
// 2.16.0-dev.17 (N1): pole editoru Upravit vybrané (pořadí = pořadí v okně)
const ME_FIELDS = ['preset', 'quality', 'enc_preset', 'deint', 'denoise', 'deband', 'sharpen', 'crop', 'maxres'];   // stejná pole jako job_editor.MULTI_FIELDS
const ME_ADDONS = ['lpcm', 'dts', 'forced', 'clean'];
const SVG_ICONS = {
  'place': '<path stroke-linecap="round" stroke-linejoin="round" d="M11.25 5.25h9M11.25 18.75h9M15 12h5.25M3.75 12h7.5m0 0L8.25 9m3 3l-3 3"/>',
  'pencil': '<path stroke-linecap="round" stroke-linejoin="round" d="M16.862 4.487l1.687-1.688a1.875 1.875 0 112.652 2.652L10.582 16.07a4.5 4.5 0 01-1.897 1.13L6 18l.8-2.685a4.5 4.5 0 011.13-1.897l8.932-8.931zm0 0L19.5 7.125M18 14v4.75A2.25 2.25 0 0115.75 21H5.25A2.25 2.25 0 013 18.75V8.25A2.25 2.25 0 015.25 6H10"/>',
  'list': '<path stroke-linecap="round" stroke-linejoin="round" d="M3.75 6.75h16.5M3.75 12h16.5m-16.5 5.25h16.5"/>',
  'chart': '<path stroke-linecap="round" stroke-linejoin="round" d="M3 13.125C3 12.504 3.504 12 4.125 12h2.25c.621 0 1.125.504 1.125 1.125v6.75C7.5 20.496 6.996 21 6.375 21h-2.25A1.125 1.125 0 013 19.875v-6.75zM9.75 8.625c0-.621.504-1.125 1.125-1.125h2.25c.621 0 1.125.504 1.125 1.125v11.25c0 .621-.504 1.125-1.125 1.125h-2.25a1.125 1.125 0 01-1.125-1.125V8.625zM16.5 4.125c0-.621.504-1.125 1.125-1.125h2.25C20.496 3 21 3.504 21 4.125v15.75c0 .621-.504 1.125-1.125 1.125h-2.25a1.125 1.125 0 01-1.125-1.125V4.125z"/>',
  'power': '<path stroke-linecap="round" stroke-linejoin="round" d="M5.636 5.636a9 9 0 1012.728 0M12 3v9"/>',
  'sun': '<path stroke-linecap="round" stroke-linejoin="round" d="M12 3v2.25m6.364.386l-1.591 1.591M21 12h-2.25m-.386 6.364l-1.591-1.591M12 18.75V21m-4.773-4.227l-1.591 1.591M5.25 12H3m4.227-4.773L5.636 5.636M15.75 12a3.75 3.75 0 11-7.5 0 3.75 3.75 0 017.5 0z"/>',
  'expand': '<path stroke-linecap="round" stroke-linejoin="round" d="M3.75 3.75v4.5m0-4.5h4.5m-4.5 0L9 9M3.75 20.25v-4.5m0 4.5h4.5m-4.5 0L9 15M20.25 3.75h-4.5m4.5 0v4.5m0-4.5L15 9m5.25 11.25h-4.5m4.5 0v-4.5m0 4.5L15 15"/>',
  'flag': '<path stroke-linecap="round" stroke-linejoin="round" d="M3 3v1.5M3 21v-6m0 0l2.77-.693a9 9 0 016.208.682l.108.054a9 9 0 006.086.71l3.114-.732a48.524 48.524 0 01-.005-10.499l-3.11.732a9 9 0 01-6.085-.711l-.108-.054a9 9 0 00-6.208-.682L3 4.5M3 15V4.5"/>',
  'clock': '<path stroke-linecap="round" stroke-linejoin="round" d="M12 6v6h4.5m4.5 0a9 9 0 11-18 0 9 9 0 0118 0z"/>',
  'moon': '<path stroke-linecap="round" stroke-linejoin="round" d="M21.752 15.002A9.718 9.718 0 0118 15.75c-5.385 0-9.75-4.365-9.75-9.75 0-1.33.266-2.597.748-3.752A9.753 9.753 0 003 11.25C3 16.635 7.365 21 12.75 21a9.753 9.753 0 009.002-5.998z"/>',
  'upload': '<path stroke-linecap="round" stroke-linejoin="round" d="M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5m-13.5-9L12 3m0 0l4.5 4.5M12 3v13.5"/>',
  'download': '<path stroke-linecap="round" stroke-linejoin="round" d="M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5M16.5 12L12 16.5m0 0L7.5 12m4.5 4.5V3"/>',
  'gpu': '<path stroke-linecap="round" stroke-linejoin="round" d="M3 5.25v14.25M3 7.5h16.5a1.5 1.5 0 011.5 1.5v6a1.5 1.5 0 01-1.5 1.5H3m4.5 0v2.25h9V16.5m-6-2.25a2.25 2.25 0 100-4.5 2.25 2.25 0 000 4.5zm5.25-3.75v3m2.25-3v3"/>',
  'cpu': '<path stroke-linecap="round" stroke-linejoin="round" d="M8.25 3v1.5M4.5 8.25H3m18 0h-1.5M4.5 12H3m18 0h-1.5m-15 3.75H3m18 0h-1.5M8.25 19.5V21M12 3v1.5m0 15V21m3.75-18v1.5m0 15V21m-9-1.5h10.5a2.25 2.25 0 002.25-2.25V6.75a2.25 2.25 0 00-2.25-2.25H6.75A2.25 2.25 0 004.5 6.75v10.5a2.25 2.25 0 002.25 2.25zm.75-12h9v9h-9v-9z"/>',
  'copy': '<path stroke-linecap="round" stroke-linejoin="round" d="M15.75 17.25v3.375c0 .621-.504 1.125-1.125 1.125h-9.75a1.125 1.125 0 01-1.125-1.125V7.875c0-.621.504-1.125 1.125-1.125H6.75a9.06 9.06 0 011.5.124m7.5 10.376h3.375c.621 0 1.125-.504 1.125-1.125V11.25c0-4.46-3.243-8.161-7.5-8.876a9.06 9.06 0 00-1.5-.124H9.375c-.621 0-1.125.504-1.125 1.125v3.5m7.5 10.375H9.375a1.125 1.125 0 01-1.125-1.125v-9.25m12 6.625v-1.875a3.375 3.375 0 00-3.375-3.375h-1.5a1.125 1.125 0 01-1.125-1.125v-1.5a3.375 3.375 0 00-3.375-3.375H9.75"/>',
  'dots': '<path stroke-linecap="round" stroke-linejoin="round" d="M6.75 12a.75.75 0 11-1.5 0 .75.75 0 011.5 0zM12.75 12a.75.75 0 11-1.5 0 .75.75 0 011.5 0zM18.75 12a.75.75 0 11-1.5 0 .75.75 0 011.5 0z"/>',
  'cog': '<path stroke-linecap="round" stroke-linejoin="round" d="M10.343 3.94c.09-.542.56-.94 1.11-.94h1.093c.55 0 1.02.398 1.11.94l.149.894c.07.424.384.764.78.93.398.164.855.142 1.205-.108l.737-.527a1.125 1.125 0 011.45.12l.773.774c.39.389.44 1.002.12 1.45l-.527.737c-.25.35-.272.806-.107 1.204.165.397.505.71.93.78l.893.15c.543.09.94.56.94 1.109v1.094c0 .55-.397 1.02-.94 1.11l-.893.149c-.425.07-.765.383-.93.78-.165.398-.143.854.107 1.204l.527.738c.32.447.269 1.06-.12 1.45l-.774.773a1.125 1.125 0 01-1.449.12l-.738-.527c-.35-.25-.806-.272-1.203-.107-.397.165-.71.505-.781.929l-.149.894c-.09.542-.56.94-1.11.94h-1.094c-.55 0-1.019-.398-1.11-.94l-.148-.894c-.071-.424-.384-.764-.781-.93-.398-.164-.854-.142-1.204.108l-.738.527c-.447.32-1.06.269-1.45-.12l-.773-.774a1.125 1.125 0 01-.12-1.45l.527-.737c.25-.35.273-.806.108-1.204-.165-.397-.505-.71-.93-.78l-.894-.15c-.542-.09-.94-.56-.94-1.109v-1.094c0 .55.398-1.02.94-1.11l.894-.149c.424-.07.765-.383.93-.78.165-.398.143-.854-.107-1.204l-.527-.738a1.125 1.125 0 01.12-1.45l.773-.773a1.125 1.125 0 011.45-.12l.737.527c.35.25.807.272 1.204.107.397-.165.71-.505.78-.929l.15-.894z"/><path stroke-linecap="round" stroke-linejoin="round" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"/>',
  'doc': '<path stroke-linecap="round" stroke-linejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 00-3.375-3.375h-1.5A1.125 1.125 0 0113.5 7.125v-1.5a3.375 3.375 0 00-3.375-3.375H8.25m0 12.75h7.5m-7.5 3H12M10.5 2.25H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c0 .621 1.125-.504 1.125-1.125V11.25a9 9 0 00-9-9z"/>',
  'search': '<path stroke-linecap="round" stroke-linejoin="round" d="M21 21l-5.197-5.197m0 0A7.5 7.5 0 105.196 5.196a7.5 7.5 0 0010.607 10.607z"/>',
  // Tabler Icons (MIT, tabler.io/icons): pauza a pokračování převodů, příjem úloh a ikony stavu workeru v bublinách –
  // jedna sada se stejnou čarou všude, kde jde o stav workeru (2.15.0-dev.9). Příjem úloh = dveře (door-enter / door)
  // s pákovou klikou místo tečky – v malé velikosti je výraznější (volba autora).
  'pause': '<path d="M6 6a1 1 0 0 1 1 -1h2a1 1 0 0 1 1 1v12a1 1 0 0 1 -1 1h-2a1 1 0 0 1 -1 -1l0 -12"/><path d="M14 6a1 1 0 0 1 1 -1h2a1 1 0 0 1 1 1v12a1 1 0 0 1 -1 1h-2a1 1 0 0 1 -1 -1l0 -12"/>',
  'play': '<path d="M7 4v16l13 -8l-13 -8"/>',
  'intake-on': '<path d="M11.5 12h3"/><path d="M3 21h18"/><path d="M5 21v-16a2 2 0 0 1 2 -2h6m4 10.5v7.5"/><path d="M21 7h-7m3 -3l-3 3l3 3"/>',
  'intake-off': '<path d="M12.5 12h3"/><path d="M3 21h18"/><path d="M6 21v-16a2 2 0 0 1 2 -2h8a2 2 0 0 1 2 2v16"/>',
  'relay': '<path d="M21 17l-18 0"/><path d="M6 10l-3 -3l3 -3"/><path d="M3 7l18 0"/><path d="M18 20l3 -3l-3 -3"/>',
  'disk-hold': '<path d="M4 6a8 3 0 1 0 16 0a8 3 0 1 0 -16 0"/><path d="M4 6v6a8 3 0 0 0 16 0v-6"/><path d="M4 12v6a8 3 0 0 0 16 0v-6"/>',
  'tool': '<path d="M7 10h3v-3l-3.5 -3.5a6 6 0 0 1 8 8l6 6a2 2 0 0 1 -3 3l-6 -6a6 6 0 0 1 -8 -8l3.5 3.5"/>',
  'disc': '<path d="M3 12a9 9 0 1 0 18 0a9 9 0 1 0 -18 0"/><path d="M11 12a1 1 0 1 0 2 0a1 1 0 1 0 -2 0"/><path d="M7 12a5 5 0 0 1 5 -5"/><path d="M12 17a5 5 0 0 0 5 -5"/>',
  'arrow-up-thin': '<path d="M12 5l0 14"/><path d="M18 11l-6 -6"/><path d="M6 11l6 -6"/>',
  'arrow-down-thin': '<path d="M12 5l0 14"/><path d="M18 13l-6 6"/><path d="M6 13l6 6"/>',
  'play-circle': '<path stroke-linecap="round" stroke-linejoin="round" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/><path stroke-linecap="round" stroke-linejoin="round" d="M15.91 11.672a.375.375 0 010 .656l-5.603 3.113a.375.375 0 01-.557-.328V8.887c0-.286.307-.466.557-.327l5.603 3.112z"/>',
  'intake': '<path stroke-linecap="round" stroke-linejoin="round" d="M9 3.75H6.912a2.25 2.25 0 00-2.15 1.588L2.35 13.177a2.25 2.25 0 00-.1.661V18a2.25 2.25 0 002.25 2.25h15A2.25 2.25 0 0021.75 18v-4.162c0-.224-.034-.447-.1-.661L19.24 5.338a2.25 2.25 0 00-2.15-1.588H15M2.25 13.5h3.86a2.25 2.25 0 012.012 1.244l.256.512a2.25 2.25 0 002.013 1.244h3.218a2.25 2.25 0 002.013-1.244l.256-.512a2.25 2.25 0 012.013-1.244h3.859M12 3v8.25m0 0l-3-3m3 3l3-3"/>',
  'refresh': '<path stroke-linecap="round" stroke-linejoin="round" d="M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0l3.181 3.183a8.25 8.25 0 0013.803-3.7M4.031 9.865a8.25 8.25 0 0113.803-3.7l3.181 3.182m0-4.991v4.99"/>',
  'info': '<path stroke-linecap="round" stroke-linejoin="round" d="M11.25 11.25l.041-.02a.75.75 0 011.063.852l-.708 2.836a.75.75 0 001.063.853l.041-.021M21 12a9 9 0 11-18 0 9 9 0 0118 0zm-9-3.75h.008v.008H12V8.25z"/>',
  'stop-sign': '<polygon stroke-linecap="round" stroke-linejoin="round" points="7.86 2 16.14 2 22 7.86 22 16.14 16.14 22 7.86 22 2 16.14 2 7.86 7.86 2"/><path stroke-linecap="round" stroke-linejoin="round" d="M9.5 9.5l5 5m0-5l-5 5"/>',
  'trash': '<path stroke-linecap="round" stroke-linejoin="round" d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0"/>',
  'chevron-up': '<path stroke-linecap="round" stroke-linejoin="round" d="M4.5 15.75l7.5-7.5 7.5 7.5"/>',
  'chevron-down': '<path stroke-linecap="round" stroke-linejoin="round" d="M19.5 8.25l-7.5 7.5-7.5-7.5"/>',
  corner: '<path stroke-linecap="round" stroke-linejoin="round" d="M15 10l5 5-5 5M4 4v7a4 4 0 004 4h12"/>',
  question: '<path stroke-linecap="round" stroke-linejoin="round" d="M9.879 7.519c1.171-1.025 3.071-1.025 4.242 0 1.172 1.025 1.172 2.687 0 3.712-.203.179-.43.326-.67.442-.745.361-1.45.999-1.45 1.827v.75M21 12a9 9 0 11-18 0 9 9 0 0118 0zm-9 5.25h.008v.008H12v-.008z"/>',
  star: '<path stroke-linecap="round" stroke-linejoin="round" d="M11.48 3.5a.56.56 0 0 1 1.04 0l2.12 5.11a.56.56 0 0 0 .48.35l5.52.44c.5.04.7.66.32.99l-4.2 3.6a.56.56 0 0 0-.18.56l1.28 5.39a.56.56 0 0 1-.84.61l-4.73-2.89a.56.56 0 0 0-.59 0l-4.73 2.89a.56.56 0 0 1-.84-.61l1.28-5.39a.56.56 0 0 0-.18-.56l-4.2-3.6a.56.56 0 0 1 .32-.99l5.52-.44a.56.56 0 0 0 .48-.35l2.12-5.11z"/>',
  'check': '<path stroke-linecap="round" stroke-linejoin="round" d="M4.5 12.75l6 6 9-13.5"/>',
  'chevron-right': '<path stroke-linecap="round" stroke-linejoin="round" d="M8.25 4.5l7.5 7.5-7.5 7.5"/>',
  'chevron-double-up': '<path stroke-linecap="round" stroke-linejoin="round" d="M4.5 12.75l7.5-7.5 7.5 7.5m-15 6l7.5-7.5 7.5 7.5"/>',
  'chevron-double-down': '<path stroke-linecap="round" stroke-linejoin="round" d="M19.5 5.25l-7.5 7.5-7.5-7.5m15 6l-7.5 7.5-7.5-7.5"/>',
  'bolt': '<path stroke-linecap="round" stroke-linejoin="round" d="M3.75 13.5l10.5-11.25L12 10.5h8.25L9.75 21.75 12 13.5H3.75z"/>',
  'film': '<path stroke-linecap="round" stroke-linejoin="round" d="M3.375 19.5h17.25m-17.25 0a1.125 1.125 0 01-1.125-1.125M3.375 19.5h1.5C5.496 19.5 6 18.996 6 18.375m-3.75 0V5.625m0 12.75v-1.5c0-.621.504-1.125 1.125-1.125m18.375 2.625V5.625m0 12.75c0 .621-.504 1.125-1.125 1.125m1.125-1.125v-1.5c0-.621-.504-1.125-1.125-1.125m0 3.75h-1.5A1.125 1.125 0 0118 18.375M20.625 4.5H3.375m17.25 0c.621 0 1.125.504 1.125 1.125M20.625 4.5h-1.5C18.504 4.5 18 5.004 18 5.625m3.75 0v1.5c0 .621-.504 1.125-1.125 1.125M3.375 4.5c-.621 0-1.125.504-1.125 1.125M3.375 4.5h1.5C5.496 4.5 6 5.004 6 5.625m-3.75 0v1.5c0 .621.504 1.125 1.125 1.125m0 0h1.5m-1.5 0c-.621 0-1.125.504-1.125 1.125v1.5c0 .621.504 1.125 1.125 1.125m1.5-3.75C5.496 8.25 6 7.746 6 7.125v-1.5M4.875 8.25C5.496 8.25 6 8.754 6 9.375v1.5m0-5.25v5.25m0-5.25C6 5.004 6.504 4.5 7.125 4.5h9.75c.621 0 1.125.504 1.125 1.125m1.125 2.625h1.5m-1.5 0A1.125 1.125 0 0118 7.125v-1.5m1.125 2.625c-.621 0-1.125.504-1.125 1.125v1.5m2.625-2.625c.621 0 1.125.504 1.125 1.125v1.5c0 .621-.504 1.125-1.125 1.125M18 5.625v5.25M7.125 12h9.75m-9.75 0A1.125 1.125 0 016 10.875M7.125 12C6.504 12 6 12.504 6 13.125m0-2.25C6 11.496 5.496 12 4.875 12M18 10.875c0 .621-.504 1.125-1.125 1.125M18 10.875c0 .621.504 1.125 1.125 1.125m-2.25 0c.621 0 1.125.504 1.125 1.125m-12 5.25v-5.25m0 5.25c0 .621.504 1.125 1.125 1.125h9.75c.621 0 1.125-.504 1.125-1.125m-12 0v-1.5c0-.621-.504-1.125-1.125-1.125M18 18.375v-5.25m0 5.25v-1.5c0-.621.504-1.125 1.125-1.125M18 13.125v1.5c0 .621.504 1.125 1.125 1.125M18 13.125c0-.621.504-1.125 1.125-1.125M6 13.125v1.5c0 .621-.504 1.125-1.125 1.125M6 13.125C6 12.504 5.496 12 4.875 12m-1.5 0h1.5m-1.5 0c-.621 0-1.125.504-1.125 1.125v1.5c0 .621.504 1.125 1.125 1.125M19.125 12h1.5m0 0c.621 0 1.125.504 1.125 1.125v1.5c0 .621-.504 1.125-1.125 1.125m-17.25 0h1.5m14.25 0h1.5"/>',
  'alert': '<path stroke-linecap="round" stroke-linejoin="round" d="M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z"/>',
  'arrow-up-circle': '<path stroke-linecap="round" stroke-linejoin="round" d="M15 11.25l-3-3m0 0l-3 3m3-3v7.5M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/>',
  'grip': '<path stroke-linecap="round" stroke-linejoin="round" d="M8.25 6.75h.008v.008H8.25V6.75zm0 5.25h.008v.008H8.25V12zm0 5.25h.008v.008H8.25v-.008zm7.5-10.5h.008v.008h-.008V6.75zm0 5.25h.008v.008h-.008V12zm0 5.25h.008v.008h-.008v-.008z"/>',
  'coffee': '<path stroke-linecap="round" stroke-linejoin="round" d="M17 9h1.5a3.5 3.5 0 010 7H17M3 9h14v7a5 5 0 01-5 5H8a5 5 0 01-5-5V9z"/><path stroke-linecap="round" stroke-linejoin="round" d="M7.5 6c0-1.2 1.2-1.8 1.2-3M12.5 6c0-1.2 1.2-1.8 1.2-3"/>',
  'beer': '<path stroke-linecap="round" stroke-linejoin="round" d="M5 9h11v10a2 2 0 01-2 2H7a2 2 0 01-2-2V9z"/><path stroke-linecap="round" stroke-linejoin="round" d="M16 11h2.5a2 2 0 012 2v3a2 2 0 01-2 2H16"/><path stroke-linecap="round" stroke-linejoin="round" d="M5 9c-1 0-1.5-.8-1.5-1.8C3.5 5.8 4.8 4.8 6 5c.6-1.4 2-2.2 3.5-2 1.2-.8 3-.5 3.8.7 1.3-.3 2.7.5 3 1.8 1 .3 1.2 1.5.7 2.5-.3.6-.7 1-1 1"/><path stroke-linecap="round" stroke-linejoin="round" d="M8.5 12.5v5.5M12.5 12.5v5.5"/>',
  'shield': '<path stroke-linecap="round" stroke-linejoin="round" d="M9 12.75L11.25 15 15 9.75m-3-7.036A11.959 11.959 0 013.598 6 11.99 11.99 0 003 9.749c0 5.592 3.824 10.29 9 11.623 5.176-1.332 9-6.03 9-11.622 0-1.31-.21-2.571-.598-3.751h-.152c-3.196 0-6.1-1.248-8.25-3.285z"/>',
  'logout': '<path stroke-linecap="round" stroke-linejoin="round" d="M15.75 9V5.25A2.25 2.25 0 0013.5 3h-6a2.25 2.25 0 00-2.25 2.25v13.5A2.25 2.25 0 007.5 21h6a2.25 2.25 0 002.25-2.25V15M12 9l-3 3m0 0l3 3m-3-3h12.75"/>',
  'key': '<path stroke-linecap="round" stroke-linejoin="round" d="M15.75 5.25a3 3 0 013 3m3 0a6 6 0 01-7.029 5.912c-.563-.097-1.159.026-1.563.43L10.5 17.25H8.25v2.25H6v2.25H2.25v-2.818c0-.597.237-1.17.659-1.591l6.499-6.499c.404-.404.527-1 .43-1.563A6 6 0 1121.75 8.25z"/>',
  'eye': '<path stroke-linecap="round" stroke-linejoin="round" d="M2.036 12.322a1.012 1.012 0 010-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178z"/><path stroke-linecap="round" stroke-linejoin="round" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"/>',
  'eye-off': '<path stroke-linecap="round" stroke-linejoin="round" d="M3.98 8.223A10.477 10.477 0 001.934 12C3.226 16.338 7.244 19.5 12 19.5c.993 0 1.953-.138 2.863-.395M6.228 6.228A10.45 10.45 0 0112 4.5c4.756 0 8.773 3.162 10.065 7.498a10.523 10.523 0 01-4.293 5.774M6.228 6.228L3 3m3.228 3.228l3.65 3.65m7.894 7.894L21 21m-3.228-3.228l-3.65-3.65m0 0a3 3 0 10-4.243-4.243m4.242 4.242L9.88 9.88"/>',
  'save': '<path stroke-linecap="round" stroke-linejoin="round" d="M17.593 3.322c1.1.128 1.907 1.077 1.907 2.185V21L12 17.25 4.5 21V5.507c0-1.108.806-2.057 1.907-2.185a48.507 48.507 0 0111.186 0z"/>',
  'plus': '<path stroke-linecap="round" stroke-linejoin="round" d="M12 4.5v15m7.5-7.5h-15"/>',
  'x': '<path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12"/>',
  'sliders': '<path stroke-linecap="round" stroke-linejoin="round" d="M10.5 6h9.75M10.5 6a1.5 1.5 0 11-3 0m3 0a1.5 1.5 0 10-3 0M3.75 6H7.5m3 12h9.75m-9.75 0a1.5 1.5 0 01-3 0m3 0a1.5 1.5 0 00-3 0m-3.75 0H7.5m9-6h3.75m-3.75 0a1.5 1.5 0 01-3 0m3 0a1.5 1.5 0 00-3 0m-9.75 0h9.75"/>',
  // 2.16.0-dev.13 (bod 8.45): trychtýř = filtry, stoh = presety, šipky = řazení, otazník v kruhu = nápověda, koště (násada, kopule, rozšířené štětiny; podle náčrtu autora) = úklid
  // seznamu, seznam s plusem = do fronty, menší obraz ve větším = verze 1080p, T = název podle šablony, % = řádky průběhu,
  // seznam se šipkou v kruhu = pravidla stop znovu (Heroicons MIT: funnel, rectangle-stack, arrows-up-down, question-mark-circle; ostatní vlastní)
  'funnel': '<path d="M12 3c2.755 0 5.455.232 8.083.678.533.09.917.556.917 1.096v1.044a2.25 2.25 0 01-.659 1.591l-5.432 5.432a2.25 2.25 0 00-.659 1.591v2.927a2.25 2.25 0 01-1.244 2.013L9.75 21v-6.568a2.25 2.25 0 00-.659-1.591L3.659 7.409A2.25 2.25 0 013 5.818V4.774c0-.54.384-1.006.917-1.096A48.32 48.32 0 0112 3z"/>',
  'stack': '<path d="M6 6.878V6a2.25 2.25 0 012.25-2.25h7.5A2.25 2.25 0 0118 6v.878m-12 0c.235-.083.487-.128.75-.128h10.5c.263 0 .515.045.75.128m-12 0A2.25 2.25 0 004.5 9v.878m13.5-3A2.25 2.25 0 0119.5 9v.878m0 0a2.246 2.246 0 00-.75-.128H5.25c-.263 0-.515.045-.75.128m15 0A2.25 2.25 0 0121 12v6a2.25 2.25 0 01-2.25 2.25H5.25A2.25 2.25 0 013 18v-6c0-.98.626-1.813 1.5-2.122"/>',
  'sort': '<path d="M3 7.5L7.5 3m0 0L12 7.5M7.5 3v13.5m13.5 0L16.5 21m0 0L12 16.5m4.5 4.5V7.5"/>',
  'help': '<path d="M9.879 7.519c1.171-1.025 3.071-1.025 4.242 0 1.172 1.025 1.172 2.687 0 3.712-.203.179-.43.326-.67.442-.745.361-1.45.999-1.45 1.827v.75M21 12a9 9 0 11-18 0 9 9 0 0118 0zm-9 5.25h.008v.008H12v-.008z"/>',
  'broom': '<g transform="translate(0.0 0.62)"><path d="M12 2v6.25"/><path d="M10.75 8.25h2.5v1.75h-2.5z"/><path d="M7.75 14c0-2.35 1.9-4 4.25-4s4.25 1.65 4.25 4"/><path d="M7.75 14c-.35 2.6-1.4 4.9-2.75 6.75h14c-1.35-1.85-2.4-4.15-2.75-6.75z"/><path d="M9.4 17.9v2.85M12 17.4v3.35M14.6 17.9v2.85"/></g>',
  'queue-add': '<g transform="translate(-0.38 -1.13)"><path d="M3.75 6.75h10.5M3.75 12h10.5M3.75 17.25h6.75M18 13.5v6m-3-3h6"/></g>',
  'res-down': '<path d="M3.75 4.5h16.5a.75.75 0 01.75.75v13.5a.75.75 0 01-.75.75H3.75a.75.75 0 01-.75-.75V5.25a.75.75 0 01.75-.75z"/><path d="M3 12h8.25a.75.75 0 01.75.75v6.75"/><path d="M18 7.5l-4.5 4.5"/><path d="M13.5 8.25V12h3.75"/>',
  'text': '<path d="M4.5 7.5V4.5h15v3M12 4.5v15m-3 0h6"/>',
  'audio': '<path stroke-linecap="round" stroke-linejoin="round" d="M19.114 5.636a9 9 0 010 12.728M16.463 8.288a5.25 5.25 0 010 7.424M6.75 8.25l4.72-4.72a.75.75 0 011.28.53v15.88a.75.75 0 01-1.28.53l-4.72-4.72H4.51c-.88 0-1.704-.507-1.938-1.354A9.01 9.01 0 012.25 12c0-.83.112-1.633.322-2.396C2.806 8.756 3.63 8.25 4.51 8.25H6.75z"/>',
  'subs': '<path stroke-linecap="round" stroke-linejoin="round" d="M4.5 5.25h15A1.75 1.75 0 0121.25 7v10a1.75 1.75 0 01-1.75 1.75h-15A1.75 1.75 0 012.75 17V7A1.75 1.75 0 014.5 5.25zM6.5 14.75h3.5m3 0h4.5M6.5 11h5.5m3 0h2.5"/>',
  'dups': '<path stroke-linecap="round" stroke-linejoin="round" d="M8.25 8.25V5.5A1.75 1.75 0 0110 3.75h8.5a1.75 1.75 0 011.75 1.75V14a1.75 1.75 0 01-1.75 1.75h-2.75M5.5 8.25H14A1.75 1.75 0 0115.75 10v8.5A1.75 1.75 0 0114 20.25H5.5a1.75 1.75 0 01-1.75-1.75V10A1.75 1.75 0 015.5 8.25zM7.5 12.75H12M7.5 15.75H12"/>',
  'percent': '<path d="M18.75 5.25l-13.5 13.5"/><path d="M9 6.75a2.25 2.25 0 11-4.5 0 2.25 2.25 0 014.5 0zM19.5 17.25a2.25 2.25 0 11-4.5 0 2.25 2.25 0 014.5 0z"/>',
  'rules': '<path d="M3.75 6.75h9M3.75 12h6M3.75 17.25h9"/><path d="M20.25 12a3.75 3.75 0 11-1.1-2.65M20.25 7.5v2.25H18"/>',
  'folder': '<path stroke-linecap="round" stroke-linejoin="round" d="M2.25 12.75V12A2.25 2.25 0 014.5 9.75h15A2.25 2.25 0 0121.75 12v.75m-8.69-6.44l-2.12-2.12a1.5 1.5 0 00-1.061-.44H4.5A2.25 2.25 0 002.25 6v12a2.25 2.25 0 002.25 2.25h15A2.25 2.25 0 0021.75 18V9a2.25 2.25 0 00-2.25-2.25h-5.379a1.5 1.5 0 01-1.06-.44z"/>',
  'wrench': '<path stroke-linecap="round" stroke-linejoin="round" d="M11.42 15.17L17.25 21A2.652 2.652 0 0021 17.25l-5.877-5.877M11.42 15.17l2.496-3.03c.317-.384.74-.626 1.208-.766M11.42 15.17l-4.655 5.653a2.548 2.548 0 11-3.586-3.586l6.837-5.63m5.108-.233c.55-.164 1.163-.188 1.743-.14a4.5 4.5 0 004.486-6.336l-3.276 3.277a3.004 3.004 0 01-2.25-2.25l3.276-3.276a4.5 4.5 0 00-6.336 4.486c.091 1.076-.071 2.264-.904 2.95l-.102.085m-1.745 1.437L5.909 7.5H4.5L2.25 3.75l1.5-1.5L7.5 4.5v1.409l4.26 4.26m-1.745 1.437l1.745-1.437m6.615 8.206L15.75 15.75M4.867 19.125h.008v.008h-.008v-.008z"/>',
  'server': '<rect x="2" y="3" width="20" height="8" rx="2" stroke-linecap="round" stroke-linejoin="round"/><rect x="2" y="13" width="20" height="8" rx="2" stroke-linecap="round" stroke-linejoin="round"/><line x1="6" y1="7" x2="6.01" y2="7" stroke-width="2.5" stroke-linecap="round"/><line x1="6" y1="17" x2="6.01" y2="17" stroke-width="2.5" stroke-linecap="round"/>',
  'windows': '<path d="M2 4.5l8-1.1v7.6H2V4.5zm9-1.3L22 1.5v9.5H11V3.2zM2 12.5h8v7.6l-8-1.1V12.5zm9 0h11v9.5l-11-1.7V12.5z" fill="currentColor" stroke="none"/>',
  'desktop': '<path stroke-linecap="round" stroke-linejoin="round" d="M9 17.25v1.007a3 3 0 01-.879 2.122L7.5 21h9l-.621-.621A3 3 0 0115 18.257V17.25m6-12V15a2.25 2.25 0 01-2.25 2.25H5.25A2.25 2.25 0 013 15V5.25m18 0A2.25 2.25 0 0018.75 3H5.25A2.25 2.25 0 003 5.25m18 0V12a2.25 2.25 0 01-2.25 2.25H5.25A2.25 2.25 0 013 12V5.25"/>',
  'compass': '<circle cx="12" cy="12" r="9.5"/><polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88" fill="currentColor" fill-opacity="0.35"/><circle cx="12" cy="12" r="1.5" fill="currentColor"/><line x1="12" y1="2.5" x2="12" y2="4.5"/><line x1="12" y1="19.5" x2="12" y2="21.5"/><line x1="2.5" y1="12" x2="4.5" y2="12"/><line x1="19.5" y1="12" x2="21.5" y2="12"/>',
  'terminal': '<path stroke-linecap="round" stroke-linejoin="round" d="M6.75 7.5l3 2.25-3 2.25m4.5 0h3m-9 8.25h13.5A2.25 2.25 0 0021 18V6a2.25 2.25 0 00-2.25-2.25H5.25A2.25 2.25 0 003 6v12a2.25 2.25 0 002.25 2.25z"/>',
  'arrow-up': '<path stroke-linecap="round" stroke-linejoin="round" d="M12 19.5v-15m0 0l-6.75 6.75M12 4.5l6.75 6.75"/>',
  'docker': '<rect x="4" y="9" width="2.6" height="2.2" rx="0.3" fill="currentColor"/><rect x="7.6" y="9" width="2.6" height="2.2" rx="0.3" fill="currentColor"/><rect x="11.2" y="9" width="2.6" height="2.2" rx="0.3" fill="currentColor"/><rect x="14.8" y="9" width="2.6" height="2.2" rx="0.3" fill="currentColor"/><rect x="7.6" y="6" width="2.6" height="2.2" rx="0.3" fill="currentColor"/><rect x="11.2" y="6" width="2.6" height="2.2" rx="0.3" fill="currentColor"/><rect x="11.2" y="3" width="2.6" height="2.2" rx="0.3" fill="currentColor"/><path stroke-linecap="round" stroke-linejoin="round" d="M2.5 12.5h15.5c.8 0 1.5-.4 2-1.1.7.2 1.6.1 2.2-.4-.3-.8-1.1-1.3-2-1.3-.2-.7-.7-1.4-1.4-1.7-.4.6-.5 1.4-.3 2.1M2.5 12.5c-.3 3.5 2.2 6.5 6.5 6.5 5 0 8.5-2.5 9.7-6.5"/>',
  'tux': '<path stroke-linecap="round" stroke-linejoin="round" d="M12 3c-2.2 0-3.5 1.8-3.5 4 0 1.2.4 2.2 1 3-.5 1-2 2.5-3.5 4-1.2 1.2-1 3.5.5 4.5 1.5 1 4 .5 5.5.5s4 .5 5.5-.5c1.5-1 1.7-3.3.5-4.5-1.5-1.5-3-3-3.5-4 .6-.8 1-1.8 1-3 0-2.2-1.3-4-3.5-4z"/><circle cx="10" cy="7" r="0.75" fill="currentColor"/><circle cx="14" cy="7" r="0.75" fill="currentColor"/><path stroke-linecap="round" stroke-linejoin="round" d="M11 9.5c.3.3.7.5 1 .5s.7-.2 1-.5"/>',
  'scale': '<path stroke-linecap="round" stroke-linejoin="round" d="M12 3v17.25m0 0c-1.472 0-2.882.265-4.185.75M12 20.25c1.472 0 2.882.265 4.185.75M18.75 4.97A48.416 48.416 0 0012 4.5c-2.291 0-4.545.16-6.75.47m13.5 0c1.01.143 2.01.317 3 .52m-3-.52l2.62 10.726c.122.499-.106 1.028-.589 1.202a5.988 5.988 0 01-2.031.352 5.988 5.988 0 01-2.031-.352c-.483-.174-.711-.703-.59-1.202L18.75 4.971zm-16.5.52c.99-.203 1.99-.377 3-.52m0 0l2.62 10.726c.122.499-.106 1.028-.589 1.202a5.989 5.989 0 01-2.031.352 5.989 5.989 0 01-2.031-.352c-.483-.174-.711-.703-.59-1.202L5.25 4.971z"/>',
  // Loga výrobců ze Simple Icons (24×24, CC0-1.0)
  'brand-intel': '<path d="M20.42 7.345v9.18h1.651v-9.18zM0 7.475v1.737h1.737V7.474zm9.78.352v6.053c0 .513.044.945.13 1.292.087.34.235.618.44.828.203.21.475.359.803.451.334.093.754.136 1.255.136h.216v-1.533c-.24 0-.445-.012-.593-.037a.672.672 0 0 1-.39-.173.693.693 0 0 1-.173-.377 4.002 4.002 0 0 1-.037-.606v-2.182h1.193v-1.416h-1.193V7.827zm-3.505 2.312c-.396 0-.76.08-1.082.241-.327.161-.6.384-.822.668l-.087.117v-.902H2.658v6.256h1.639v-3.214c.018-.588.16-1.02.433-1.299.29-.297.642-.445 1.044-.445.476 0 .841.149 1.082.433.235.284.359.686.359 1.2v3.324h1.663V12.97c.006-.89-.229-1.595-.686-2.09-.458-.495-1.1-.742-1.917-.742zm10.065.006a3.252 3.252 0 0 0-2.306.946c-.29.29-.525.637-.692 1.033a3.145 3.145 0 0 0-.254 1.273c0 .452.08.878.241 1.274.161.395.39.742.674 1.032.284.29.637.526 1.045.693.408.173.86.26 1.342.26 1.397 0 2.262-.637 2.782-1.23l-1.187-.904c-.248.297-.841.699-1.583.699-.464 0-.847-.105-1.138-.321a1.588 1.588 0 0 1-.593-.872l-.019-.056h4.915v-.587c0-.451-.08-.872-.235-1.267a3.393 3.393 0 0 0-.661-1.033 3.013 3.013 0 0 0-1.02-.692 3.345 3.345 0 0 0-1.311-.248zm-16.297.118v6.256h1.651v-6.256zm16.278 1.286c1.132 0 1.664.797 1.664 1.255l-3.32.006c0-.458.525-1.255 1.656-1.261zm7.073 3.814a.606.606 0 0 0-.606.606.606.606 0 0 0 .606.606.606.606 0 0 0 .606-.606.606.606 0 0 0-.606-.606zm-.008.105a.5.5 0 0 1 .002 0 .5.5 0 0 1 .5.501.5.5 0 0 1-.5.5.5.5 0 0 1-.5-.5.5.5 0 0 1 .498-.5zm-.233.155v.699h.13v-.285h.093l.173.285h.136l-.18-.297a.191.191 0 0 0 .118-.056c.03-.03.05-.074.05-.136 0-.068-.02-.117-.063-.154-.037-.038-.105-.056-.185-.056zm.13.099h.154c.019 0 .037.006.056.012a.064.064 0 0 1 .037.031c.013.013.012.031.012.056a.124.124 0 0 1-.012.055.164.164 0 0 1-.037.031c-.019.006-.037.013-.056.013h-.154Z" fill="currentColor" stroke="none"/>',
  'brand-amd': '<path d="M18.324 9.137l1.559 1.56h2.556v2.557L24 14.814V9.137zM2 9.52l-2 4.96h1.309l.37-.982H3.9l.408.982h1.338L3.432 9.52zm4.209 0v4.955h1.238v-3.092l1.338 1.562h.188l1.338-1.556v3.091h1.238V9.52H10.47l-1.592 1.845L7.287 9.52zm6.283 0v4.96h2.057c1.979 0 2.88-1.046 2.88-2.472 0-1.36-.937-2.488-2.747-2.488zm1.237.91h.792c1.17 0 1.63.711 1.63 1.57 0 .728-.372 1.572-1.616 1.572h-.806zm-10.985.273l.791 1.932H2.008zm17.137.307l-1.604 1.603v2.25h2.246l1.604-1.607h-2.246z" fill="currentColor" stroke="none"/>',
  'brand-nvidia': '<path d="M8.948 8.798v-1.43a6.7 6.7 0 0 1 .424-.018c3.922-.124 6.493 3.374 6.493 3.374s-2.774 3.851-5.75 3.851c-.398 0-.787-.062-1.158-.185v-4.346c1.528.185 1.837.857 2.747 2.385l2.04-1.714s-1.492-1.952-4-1.952a6.016 6.016 0 0 0-.796.035m0-4.735v2.138l.424-.027c5.45-.185 9.01 4.47 9.01 4.47s-4.08 4.964-8.33 4.964c-.37 0-.733-.035-1.095-.097v1.325c.3.035.61.062.91.062 3.957 0 6.82-2.023 9.593-4.408.459.371 2.34 1.263 2.73 1.652-2.633 2.208-8.772 3.984-12.253 3.984-.335 0-.653-.018-.971-.053v1.864H24V4.063zm0 10.326v1.131c-3.657-.654-4.673-4.46-4.673-4.46s1.758-1.944 4.673-2.262v1.237H8.94c-1.528-.186-2.73 1.245-2.73 1.245s.68 2.412 2.739 3.11M2.456 10.9s2.164-3.197 6.5-3.533V6.201C4.153 6.59 0 10.653 0 10.653s2.35 6.802 8.948 7.42v-1.237c-4.84-.6-6.492-5.936-6.492-5.936z" fill="currentColor" stroke="none"/>',
  'brand-arm': '<path d="M5.419 8.534h1.614v6.911H5.419v-.72c-.71.822-1.573.933-2.07.933C1.218 15.658 0 13.882 0 11.985c0-2.253 1.542-3.633 3.37-3.633.507 0 1.4.132 2.049.984zm-3.765 3.491c0 1.198.751 2.202 1.918 2.202 1.015 0 1.959-.74 1.959-2.181 0-1.512-.934-2.233-1.959-2.233-1.167-.01-1.918.974-1.918 2.212zm7.297-3.49h1.613v.618a3 3 0 0 1 .67-.578c.314-.183.619-.233.984-.233.396 0 .822.06 1.269.324l-.66 1.462a1.432 1.432 0 0 0-.822-.244c-.345 0-.69.05-1.005.376-.446.477-.446 1.136-.446 1.593v3.582H8.94zm5.56 0h1.614v.639c.538-.66 1.177-.822 1.705-.822.72 0 1.4.345 1.786 1.015.579-.822 1.441-1.015 2.05-1.015.842 0 1.573.396 1.969 1.086.132.233.365.74.365 1.745v4.272h-1.614V11.65c0-.771-.08-1.086-.152-1.228-.101-.264-.345-.609-.923-.609-.396 0-.741.213-.954.508-.284.395-.315.984-.315 1.572v3.562H18.43V11.65c0-.771-.081-1.086-.152-1.228-.102-.264-.345-.609-.924-.609-.396 0-.74.213-.954.508-.284.395-.314.984-.314 1.572v3.562h-1.573z" fill="currentColor" stroke="none"/>'
};

const HB_APP = createApp({
  render: (window.HB_RENDER || {})[''],              // šablona z index.html přeložená předem (web/build-app.js, 2.20.0-dev.18); když není, přeloží ji prohlížeč
  data() {
    const pagInit = localStorage.getItem('hb_enable_pagination') === 'true';
    return {
      windowWidth: typeof window !== 'undefined' ? window.innerWidth : 1280,
      secForm: { new1: '', new2: '', cur: '', remember: true, logoutOthers: true, disablePw: '', name: '', busy: false },
      secNet: { home_bypass: false, networksText: '', behind_proxy: false, proxiesText: '', trust_cf_header: false, public_stats: true },
      secDevices: [],
      secPk: { usable: false, https: false, lib: true, rp_id: '', items: [] },   // passkeys (krok 3)
      secNetUserToggled: null,       // karta „Síť a přístup“: null = auto (otevřena jen při proxy_hint), true/false = volba uživatele
      secConfirm: '',               // dvojí potvrzení důležitých tlačítek Zabezpečení (vždy, bez ohledu na volbu dvojkliku)
      secHasSession: false,          // přihlášen přes relaci (ne přes domácí síť) → nabídnout Odhlásit se
      mobileSetList: true,           // mobil: Nastavení začíná seznamem sekcí (rozcestník), po výběru jedna sekce s „‹ Nastavení“
      uiLang: (typeof localStorage !== 'undefined' && localStorage.getItem('hb_ui_lang')) || (typeof navigator !== 'undefined' && /^(cs|sk)\b/.test((navigator.language || navigator.userLanguage || '').toLowerCase()) ? 'cs' : 'en'),
      langLockUntil: 0,
      _lastFaviconKey: '',
      isFetchingState: false,
      pendingForcedFetch: false,
      isFetchingLogs: false,
      availableLangs: window.HB_AVAILABLE_LANGS || [{code:'en', label:'English'}, {code:'cs', label:'Čeština'}],
      activeTab: 'queue',
      // Nové úlohy (2.16, BETA): zdroje z Inputs načtené Managerem (prep.py), výběr zdrojů a detail
      prep: { items: [], ver: 0, live: {}, engine: {}, loaded: false, hbVersion: '', hbPending: false, clusterHbVersion: '', inputsOk: true, limits: {}, drafts: {} },
      prepSel: [],
      prepSelJobs: [],          // vybrané jednotlivé úlohy (2.16.0-dev.11): bonusy, díly seriálu …
      prepSelLast: null,        // poslední kliknutý zdroj nebo série ('s:' + klíč) – odkud vede úsek Shift + kliknutí
      prepSelLastJob: null,     // totéž pro úlohy uvnitř zdroje: { row, draft }
      prepIntroOk: (() => { try { return localStorage.getItem('hb_prep_intro_ok') === '1'; } catch (e) { return false; } })(),   // úvod Přípravy do „Rozumím“ (dev.12)
      prepPresetAll: {},        // řádky, kde výběr presetu ukazuje všechny presety („Další presety…“)
      prepConfirm: '',
      prepQWarn: {},                 // úloha přeskočená v Do fronty kvůli varování: číslo rozpracované úlohy → kódy (2.16.0-dev.31)
      prepQueueAsk: null,       // 2.16.0-dev.15 (R13): Do fronty s úlohami Zkontrolovat – {ready, review, why}
      prepPicker: { open: false, rel: '', parent: null, rootName: '', dirs: [], files: [], hidden: 0, truncated: false, sel: [], last: null, recursive: true, loading: false, adding: false, error: '', q: '', filter: 'all', keep: true, added: 0, sort: 'changed', dir: 'desc',
                    target: '', elapsed: 0, retry: null },   // 2.16.0-dev.31: načítaná složka, sekundy čekání, složka pro Zkusit znovu
      // Nové úlohy (2.16.0-dev.4): filtr podle stavu práce a řazení (prohlížeč si je pamatuje), vysvětlení, rozbalené
      // úlohy filmů a díly seriálů, potvrzení úklidu a odebrání jednoho řádku, hledání v presetech
      prepFilter: 'all',
      flashJob: 0,                   // úloha, na kterou vedl štítek z Přípravy – krátce pulzuje (2.16.0-dev.28)
      prepQ: '',                     // Nové úlohy: hledání textem (2.16.0-dev.7) – jen v paměti stránky
      prepQLive: '',                 // hledaný text, podle kterého se filtruje (S10: 150 ms po posledním znaku, smazání hned)
      prepSortKey: 'added',          // 2.16.0-dev.8: řazení = klíč + směr (záhlaví sloupců i výběr Řadit)
      prepSortDir: 'desc',
      edDtsHot: false,               // 2.16.0-dev.8: najetí na Sloučit zvýrazní dvojice DTS-HD MA + jádro
      prepHelpOpen: false,
      prepSearchOpen: false,         // hledání v Nových úlohách pod ikonou lupy (2.16.0-dev.13)
      prepSortOpen: false,           // nabídka Řadit v liště Nových úloh (2.16.0-dev.13)
      prepConfirmClean: '',          // co čeká na druhé kliknutí: 'done' | 'missing' | 'both'
      prepCleanOpen: false,          // nabídka Uklidit: převedené, nenalezené, nebo obojí (2.20.0-dev.23)
      prepConfirmRow: 0,
      setDraft: {},                // rozepsané hodnoty polí s okamžitým uložením (2.16.0-dev.9, setDraftVal)
      prepTableResetArmed: false,  // Nastavení → tabulka „Který preset kdy“: Obnovit výchozí (dvojí potvrzení)
      prepGrainResetArmed: false,  // totéž u tabulky zrna (2.20.0-dev.1)
      prepTableRes: PREP_TABLE_RES,
      prepTableKinds: PREP_TABLE_KINDS,
      prepOpenJobs: {},
      prepOpenSeries: {},
      prepShutShows: {},        // zavřené řádky celého seriálu (2.19.0-dev.4; výchozí = otevřený, série jsou vidět)
      prepBulkBusy: '',
      // hromadná akce na pozadí (2.17.0-dev.4): stav z Manageru, zvolená hodnota hned v liště, průběh až po chvilce
      prepTask: { id: 0, kind: '', action: '', value: null, total: 0, done: 0, running: false },
      prepTaskPending: null,
      prepBatch: [],                                  // zdroje, na kterých se od posledního klidu pracovalo (souhrn „hotovo 3 z 8“)
      prepTaskShow: false,
      prepNamingPreview: [],
      ppSearch: '',
      // ukázka se zvukem (2.20.0-dev.12): q = čí (úloha v editoru nebo titul zdroje), n = kolik míst, at a st = nabídka stop a titulků
      sizeW: { open: false, d: null, err: '', busy: false, add: { pk: '', rf: '', pre: '' } },          // velikost souboru podle ukázek (2.20.0-dev.16)
      sample: { open: false, q: null, name: '', n: 1, i: 0, audio: 0, sub: 0, at: [], st: [], geo: null, url: '', pos: null, svc: null, frac: 0, err: '' },
      prepDetail: { open: false, id: 0, src: null, error: '', showHidden: false, busy: false, confirm: '', versSel: [], more: false,
                    exp: {}, thumbs: {} },          // náhledy titulů po rozbalení (2.16.0-dev.7)
      prepDetailBack: null,          // 2.16.0-dev.17: zdroj, do jehož detailu se vrátit po zavření editoru / hromadných úprav
      framesUsage: null,             // Nastavení → Nové úlohy: obsazení mezipaměti náhledů
      framesClearConfirm: false,
      // Nové úlohy (2.16.0-dev.3): editor úlohy (nová úloha ze zdroje i čekající úloha ve frontě) a presety
      ed: { open: false, mode: '', id: 0, token: '', loading: false, busy: false, error: '', m: null, task: null, outName: '',
            presetKey: '', dtsMode: '', dtsWas: {}, addonsSet: {}, rebuiltItem: null, tab: 'summary', seq: 0, changed: '', confirm: '', checks: [],
            lockLost: false, saving: false, cliCopied: false, srtSel: '', inflight: false, pending: false, timer: null,
            save: { open: false, name: '', desc: '', replace: false, busy: false },
            queued: [],
            af: -1,                    // 2.17.0-dev.2: okno zvukových filtrů stopy (index v AudioTracks, -1 = zavřené)
            fr: { state: '', key: '', frames: [], i: 0, svc: null, err: '', mode: 'result', zoom: 'fit', big: null, alt: null, bigBusy: false, hold: false, drag: false, full: false, real: false, tryBusy: null, tryErr: '', tries: { sig: '', v: {} }, tryAll: -1 } },
      edOpts: null,                  // nabídky editoru z HandBrakeCLI Manageru (/api/v2/editor/options)
      edEnc: {},                     // kodér → předvolby, ladění, profily, levely
      edJobForce: 0,                 // úloha otevřená jinde: druhé kliknutí na Upravit ji otevře i tak
      presets: { items: [], loaded: false, builtin: {}, def: 'auto', interlaceAuto: false, hbVersion: '' },
      pp: { open: false, sel: [], confirm: '', renameKey: '', renameVal: '', replace: false, importing: false, result: null },
      // 2.16.0-dev.17 (N3): RF jezdcem s číslem i pro víc úloh (lišta výběru, detail zdroje)
      rfPop: { open: false, where: '', v: 20, v0: 20, mixed: '', n: 0, x: 0, y: 0 },
      // 2.16.0-dev.17 (N1): Upravit vybrané – editor nad víc rozpracovanými úlohami; uloží se jen pole, na která
      // uživatel sáhl (set); u celé série / disku se změny zapamatují i pro díly načtené později (remember)
      me: { open: false, loading: false, busy: false, error: '', ids: [], n: 0, f: {}, addons: {}, reviewed: 0, names: [],
            set: {}, group: null, remember: false },
      // 2.16.0-dev.17 (N1): Převést znovu u disku se seriálem – výběr dílů a bonusů
      again: { open: false, src: null, items: [], sel: [], busy: false },
      // 2.16.0-dev.17 (R14): okno presetu – doplňky HB Clusteru a pravidla stop jednoho presetu
      ppx: { open: false, key: '', p: null, addons: {}, mode: 'settings', rules: null, saved: '', ask: false, busy: false },
      progTick: 0,                   // plynulý průběh běžících úloh – zvyšuje se po 500 ms (_progTickRun)
      pulseAddWorkerBtn: false,      // „+“ Přidat worker na záložce Workery (bez workerů chvíli pulzuje)
      monToolsUserToggled: null,     // null = auto-rozbalit jen při chybě nástrojů/úložiště, true/false = volba uživatele
      changelogSeenVersion: (() => { try { return localStorage.getItem('hb_changelog_seen') || ''; } catch (e) { return ''; } })(),
      searchQuery: '',
      queueFiltersExpanded: false,
      moreFiltersOpen: false,        // Dokončené / Hledání: výběry Preset / Worker / Verze a štítky filtrů
      historySearchOpen: false,      // Dokončené: hledání a filtry pod ikonou lupy jako ve Frontě (2.16.0-dev.13)
      selDockMore: false,            // mobil: lišta výběru Přípravy – rozbalené další akce (⋯)
      jobMenu: 0,                    // mobil: otevřená nabídka ⋯ čekající úlohy (id úlohy)
      hdrNotice: 0,                  // hlavička na PC: které provozní upozornění je vidět (ostatní pod „+N“)
      queueView: (() => { try { return localStorage.getItem('hb_queue_view') === 'plan' ? 'plan' : 'list'; } catch (e) { return 'list'; } })(),   // Fronta: Seznam | Plán (chytrá fronta)
      place: { id: 0, data: null, err: '', kind: '', names: [], up: false, busy: false, due: null },   // otevřená nabídka Zařazení ve frontě (id úlohy, -1 = vybrané)
      moreActionsOpen: false,        // nabídka ⋯ v liště (duplicity, mazání historie)
      mobileMoreOpen: false,         // mobil: nabídka „Více“ ve spodní liště
      tipsSeen: [],                  // jednorázové tipy, které uživatel už zavřel (ui_pref tips_seen)
      confirmingMenuAction: '',      // nevratná akce z nabídky čeká na druhé kliknutí
      queuePerPagePref: 50,          // Fronta: úloh na stránku při zapnutém stránkování (ui_pref queue_per_page)
      searchInQueue: true,
      searchInCompleted: false,
      searchInPrep: true,            // globální hledání: i Příprava (2.16.0-dev.13)
      highlightedWorker: '',
      _highlightWorkerTimer: null,
      settingsSnapshot: null,
      _settingsMutationSeq: 0,
      workerBubbleTip: {
        visible: false, x: 0, y: 0, workerName: '', version: '', targetVersion: '',
        needsUpdate: false, syncingTools: false, pendingTools: [], pendingToolsCount: 0,
        activeJobs: 0, usedSlots: 0, maxSlots: 0,
        cpuLine: '', ramLine: '', diagLine: ''
      },
      filterStatus: 'ALL',
      filterPreset: '',
      filterRes: '',
      filterWorker: '',
      filterVersion: '',
      filterPremux: '',
      filterEncDev: '',              // filtr „Na čem“: cpu / gpu (všechny grafiky) / nvidia / intel / amd / mf / apple (2.14)
      filterNetFallback: false,
      filterIneffective: false,
      historySortKey: 'completed_at',
      historySortDir: 'desc',
      historyPage: 1,
      historyPerPage: 50,
      workersPlacementMode: localStorage.getItem('hb_workers_placement') || 'auto',
      // Barevné téma: uiTheme platí všude (web ve všech prohlížečích, okno Windows workeru), themeOwn jen v tomto prohlížeči
      // ('' = podle Manageru). Stránka ho má v <html data-theme> už od začátku – vloží ho Manager, vlastní volbu skript v hlavičce.
      uiTheme: (() => { let v = ''; try { v = JSON.parse(localStorage.getItem('hb_pref_theme') || '""'); } catch (e) {} const d = document.documentElement.getAttribute('data-theme'); return UI_THEMES.includes(v) ? v : (UI_THEMES.includes(d) ? d : 'dark'); })(),
      themeOwn: (() => { try { const v = localStorage.getItem('hb_theme'); return UI_THEMES.includes(v) ? v : ''; } catch (e) { return ''; } })(),
      // Pohyb loga v hlavičce: on = dýchání při převodu + krátké animace při událostech, events = jen události, off = bez pohybu
      logoMotion: (() => { try { const v = JSON.parse(localStorage.getItem('hb_pref_logo_motion') || '"on"'); return ['on', 'events', 'off'].includes(v) ? v : 'on'; } catch (e) { return 'on'; } })(),
      logoFx: '',
      logoHovered: false,
      sidebarSide: localStorage.getItem('hb_sidebar_side') || 'right',
      // Šířka stránky (2.20.0-dev.20): normal = obsah nejvýš 1 600 px, wide = 2 000 px, full = přes celé okno. V <html data-width> ji vloží už Manager.
      pageWidth: (() => { const w = document.documentElement.getAttribute('data-width'); return PAGE_WIDTHS.includes(w) ? w : 'normal'; })(),
      headerOverflowing: false,
      bubblesMeasure: { sig: '', avail: 0, needW: 0 },
      bubbleContent: { sig: '', px: 0 },   // změřená šířka obsahu bublin v hlavičce (pro stav štítků sig)
      cardShowDestPath: localStorage.getItem('hb_card_dest') !== 'false',
      cardShowPreset: localStorage.getItem('hb_card_preset') !== 'false',
      cardShowTechBadges: localStorage.getItem('hb_card_tech') !== 'false',
      enablePagination: pagInit,
      showQueueEta: localStorage.getItem('hb_show_eta') !== 'false',
      queuePage: 1,
      queueShown: LIST_BOOT, queueCardH: 150,           // kolik karet fronty je vykreslených (queueCards) a jak je karta v průměru vysoká
      prepShown: LIST_BOOT, prepRowH: LIST_PHONE ? 155 : 110,      // totéž pro Přípravu (prepWin); na telefonu jsou karty vyšší
      perPage: pagInit ? 50 : 10000,
      requireTwoClickConfirm: localStorage.getItem('hb_two_click') !== 'false',
      secNetBase: '',                 // Síť a přístup: hodnoty naposledy načtené do formuláře (2.16.0-dev.15, P27)
      prepEpisodePreview: [],         // Nastavení → Příprava: náhled názvů dílů seriálu (2.16.0-dev.15)
      prepEpisodeTplDefault: '{series} - S{season}E{episode}< - {ep_title}>',
      confirmingResetStats: false,
      confirmingDeleteWorkerStats: '',
      _delStatsTimer: null,
      confirmingStopAll: false,
      confirmingWorkerStop: {},
      confirmingWorkerDelete: {},
      // 2.15.0-dev.15: potvrzení smazání workeru – volby Zrušit i schválení (jen se zapnutým schvalováním) a Smazat i historii
      delWorkerModal: { open: false, name: '', approval: false, revoke: true, history: false, statsCount: 0, busy: false },
      confirmingWorkerUpdate: {},
      gpuRetestPending: {},   // test grafiky (2.14): worker_name -> {at, ts} po kliknutí na „Otestovat znovu“
      gpuFixOpen: {},         // karta workeru: otevřený návod „Jak zapnout“ u grafiky bez přístupu (klíč worker|výrobce, 2.15.0-dev.11)
      gpuPmOpen: {},          // karta workeru: otevřený návod na celkové vytížení Intelu (PERFMON) u pruhu vytížení (2.15.0-dev.13)
      confirmingBulkAction: '',
      _bulkConfirmTimer: null,
      confirmingHistoryDelSel: false,
      _histDelSelTimer: null,
      confirmingHistoryDelMap: {},
      _histDelTimers: {},
      confirmingForceReinstall: false,
      _forceReinstallTimer: null,
      confirmingClearSmb: false,
      _clearSmbTimer: null,
      expandedWorkerHistory: {},
      isUploadingToolset: false,
      toolsetUploadJson: null,
      isCheckingGitHub: false,
      isUpdatingFromGitHub: false,
      updateWaitActive: false,
      otaClientStart: 0,
      otaNow: Date.now(),
      otaWentDown: false,
      settingsDirty: false,
      setAdvPref: false,              // Nastavení: ukazovat i rozšířené možnosti (2.17.0-dev.11); setAdvPeek = jen teď (odkaz na skrytou volbu)
      setAdvPeek: false,
      helpOpen: {},                   // Nastavení: která vysvětlení jsou otevřená přes „?“ (klíč textu → true)
      helpDetailed: false,            // Nastavení: u všech voleb celý popis (2.16.0-dev.18, N6)
      isSavingSettings: false,
      smbSettingsTest: { running: false, result: null },
      bulkStagingSelect: 'Všechny formáty',
      bulkPowerSelect: 'AUTO',
      bulkNight: '22:00-06:00',
      bulkDefaultsLoaded: false,
      isFileDragging: false,
      dragDepth: 0,
      selectedIds: [],
      lastCheckedId: null,
      lastHistoryCheckedId: null,
      selectedHistoryIds: [],
      busyJobs: {},
      confirmingMap: {},
      noPremuxArm: null,             // „Převést bez Pre-Muxu“ – první kliknutí (2.16.0-dev.14)
      cutArm: null,                  // „Převést i tak“ u neúplného zdroje – první kliknutí (2.20.0-dev.7)
      confirmTimers: {},
      rowShiftFreezeUntil: 0,
      isDragging: false,
      pausePollingUntil: 0,
      changelogOpenMap: { 0: true, 1: true },
      logsTabActiveWorker: 'ALL',
      logSources: [],
      logsNewCount: 0,
      logsUserScrolled: false,
      confirmingClearLogs: false,
      logsAutoScroll: true,
      logsSearchQuery: '',
      logsSearchOpen: false,         // Živé logy: hledání pod ikonou lupy (2.16.0-dev.13)
      logsOnlyErrors: false,
      logsHideProgress: false,
      logsRange: 'live',             // Období Živých logů: live (paměť Manageru) / 1 / 7 / 30 dní ze souborů (2.17.0-dev.14)
      logsShown: LOGS_PAGE,          // kolik nejnovějších řádků je vykreslených (Zobrazit starší přidá další)
      logsHist: { mgr: [], wrk: [], from: 0, loading: false, err: false, truncated: false },
      inspectLog: { id: 0, open: false, loading: false, err: false, rows: [] },
      moveButtons: [
        { act: 'to_top', ico: 'chevron-double-up', tipKey: 'mv_to_top' },
        { act: 'up', ico: 'chevron-up', tipKey: 'mv_up' },
        { act: 'down', ico: 'chevron-down', tipKey: 'mv_down' },
        { act: 'to_bottom', ico: 'chevron-double-down', tipKey: 'mv_to_bottom' }
      ],
      bulkBarBtns: [
        { act: 'to_top', ico: 'chevron-double-up', labelKey: 'mv_to_top', cls: 'hb-btn-sec' },
        { act: 'to_bottom', ico: 'chevron-double-down', labelKey: 'mv_to_bottom', cls: 'hb-btn-sec' },
        { act: 'pause', ico: 'pause', labelKey: 'bulk_pause', cls: 'hb-btn-sec' },
        { act: 'resume', ico: 'refresh', labelKey: 'bulk_resume', cls: 'hb-btn-sec' },
        { act: 'cancel', ico: 'stop-sign', labelKey: 'bulk_stop', confirmKey: 'bulk_stop_confirm', destructive: true, cls: 'hb-btn-warn' },
        { act: 'delete', ico: 'trash', labelKey: 'bulk_delete', confirmKey: 'bulk_delete_confirm', destructive: true, cls: 'hb-btn-danger' }
      ],
      state: {
        manager_version: '',
        worker_target_version: '',
        settingsSection: 'general',
        maintenance_mode: false,
        output_storage: { free_gb: 0, total_gb: 0, effective_free_gb: 0, min_free_gb: 10, is_low_space: false },
        github_updater: { image: 'ghcr.io/maseklab/hb-manager:latest', remote_version: '', remote_digest: '', local_digest: '', update_available: false, digest_update: false, checked_at: 0, last_error: '', updating: false, phase: 'idle', docker_sock_available: false },
        ghcr_images: { manager: 'ghcr.io/maseklab/hb-manager:latest', worker: 'ghcr.io/maseklab/hb-worker:latest', project_url: 'https://github.com/maseklab/hb-cluster' },
        kofi_url: 'https://ko-fi.com/maseklab',
        storage_mounts: {},
        nas_volumes: [],
        nas_stall: {},
        settings: {
          ui_lang: 'en',
          onboarding_done: false,
          auto_clean_history: false, convert_ass_to_srt: false, ass_srt_mode: 'keep_both', auto_clean_empty_subs: true,
          auto_extract_forced_subs: true, burn_in_subs: 'respect', dts_hd_mode: 'keep_both', write_mkv_stats: true, audio_gap_fill: true, write_encoding_tags: true, prep_interlace_auto: true, lpcm_passthru: true,
          prep_scan_parallel: 2, prep_scan_where: 'auto', prep_frames_cache_mb: 500, prep_film_folder: 'bonus', prep_folder_tpl: '{title} ({year})', prep_default_preset: 'auto', prep_add_1080p: 'never', prep_auto_clean: true, prep_auto_clean_days: 7,
          prep_track_rules: { scope: 'hbc_user', langs: [], others: 'drop', commentary: 'keep', ac3: '448', sub_order: true },
          prep_naming: { profile: 'off', template: '{title} ({year})< - {edition}>' },
          gpu_hw_decode: true, qsv_low_power: true,
          smart_premux: false, ineffective_action: 'both', ineffective_prefix: '[HIGHER_BITRATE]_',
          ineffective_subfolder: '_HIGHER_BITRATE_THAN_SOURCE',
          auto_update_binaries: true, auto_update_cluster: true,
          default_staging_mode: 'Všechny formáty', default_power_mode: 'AUTO',
          default_use_local_temp: true, default_prioritize_4k: false,
          telemetry_source: 'both', worker_cpu_source: 'both', worker_ram_source: 'both', ram_format: 'gb_ratio',
          min_free_output_gb: 10.0, nas_low_pct: 2.0, continue_encoding_on_disk_full: true, hand_over: true, smart_queue_4k_h: 24, smart_queue_flow: true, tune_new_workers: true,
          win_default_inputs_dir: '', win_default_outputs_dir: '',
          smb_username: '', smb_password: '',
          linux_default_inputs_dir: '/mnt/nas/inputs', linux_default_outputs_dir: '/mnt/nas/outputs', linux_default_temp_dir: '/mnt/nvme/hb_temp'
        },
        binaries: {},
        binary_generation: 1,
        toolset: { channel: 'latest', busy: false, phase: '', platforms: {}, missing_binaries: [], active: null, newest: null, update_available: false },
        workers: [],
        queue: [],
        analytics: {}
      },
      historyList: [],
      historyTotal: -1,            // kolik dokončených úloh je v databázi (-1 = ještě se nenačetly; při načítání po částech víc než historyList)
      historyLoading: false,
      logsData: { manager_logs: [], workers_with_logs: [], selected_worker: 'ALL', worker_logs: [] },
      changelogText: '',
      inspectModal: { open: false, data: null },
      dupModal: { open: false, exact: [], diff: [], keepMode: 'newer', includeDiff: false, armed: '' },
      showOnboardingModal: false,
      stateLoaded: false,            // true po prvním načtení stavu → do té doby neukazovat „0 online“, průvodce ani „Fronta je prázdná“ (problikávalo při načtení stránky)
      onboardingStep: 1,
      onbVidDetails: false,          // průvodce krok 3: podrobné srovnání s HandBrake je sbalené (stačí vybrat Doporučeno / Přesně jako HandBrake)
      onbSecWantEnable: true,
      _onboardingChecked: false,
      addWorkerModal: {
        open: false,
        tab: 'windows',
        preapprove: true,          // Zabezpečení: předschválit worker z balíčku (1 h)
        dlToken: '',
        dlExp: 0,
        workerName: 'Win-Worker-1',
        managerUrl: typeof window !== 'undefined' ? window.location.origin : 'http://192.168.1.100:8383',
        winInputsDir: '',
        winOutputsDir: '',
        winUseCustomTemp: false,
        winTempDir: 'C:\\HB_Temp',
        winAutostartMode: 'after_login',
        winSleepMode: 'encoding',
        winWakeCheck: true,
        winTray: true,
        winDesktopShortcut: true,
        winStartMenuShortcut: true,
        includeBinaries: false,
        showSmbSection: false,
        smbUsername: '',
        smbPassword: '',
        smbShowPassword: false,
        isTestingSmb: false,
        smbTestResult: null,
        linWorkerName: 'Linux-Worker-1',
        linDeployMode: 'portainer',
        linDataDir: '/opt/hb_worker/linux-worker-1',
        linInputsDir: '/mnt/nas/inputs',
        linOutputsDir: '/mnt/nas/outputs',
        linUseCustomTemp: false,
        linTempDir: '/mnt/nvme/hb_temp',
        linMountDockerSock: true,
        // Grafika pro převody (2.15, část B): [] = žádná, 'intel' (předá /dev/dri – Quick Sync), 'nvidia' (rezervace NVIDIA);
        // od 2.15.0-dev.12 i obě zároveň (počítač s oběma grafikami, např. notebook) – vždy v pořadí intel, nvidia
        linGpus: [],
        linGpuPerfmon: false        // celkové vytížení Intelu (cap_add PERFMON), jen se zvoleným Intelem
      },
      smbModal: {
        open: false,
        domain: '',
        username: '',
        password: '',
        showPassword: false
      },
      workerCapPrev: {},
      expandedWinSettings: {},
      expandedWorkerSettings: {},
      bulkExpanded: false,
      expandedCustomCpu: {},
      slotsFlash: {},
      dbBackups: [],
      workerWinDrafts: {},
      metricPopover: {
        visible: false,
        x: 0,
        y: 0,
        kind: 'video',
        title: '',
        rows: []
      },
      netFallbackTip: {
        visible: false,
        x: 0,
        y: 0,
        text: ''
      },
      toasts: [],
      selectedStatsWorker: 'Unknown',
      copiedKey: '',
      _copiedTimer: null,
      kofiHour: new Date().getHours(),
      kofiUrl: 'https://ko-fi.com/maseklab',
      kofiTimer: null,
      pollTimer: null,
      ghcrTimer: null,
      resizeObserver: null
    };
  },
  computed: {
    otaActive() {
      return Boolean(this.updateWaitActive || this.isUpdatingFromGitHub || this.state.github_updater?.updating);
    },
    otaProgress() {
      const pr = this.state.github_updater?.progress || {};
      const total = Number(pr.total_steps || 4) || 4;
      let step = Number(pr.step || 0) || (this.otaActive ? 1 : 0);
      let pct = Number(pr.percent || 0);
      let detail = String(pr.detail || '');
      if (this.otaWentDown) {
        step = total;
        pct = Math.max(pct, 97);
        detail = this.t('ota_prog_waiting_back');
      }
      let elapsed = Number(pr.elapsed_sec || 0);
      if (this.otaClientStart) elapsed = Math.max(elapsed, Math.round((this.otaNow - this.otaClientStart) / 1000));
      step = Math.min(total, Math.max(1, step));
      return {
        step, total, detail, elapsed,
        percent: Math.min(100, Math.max(0, Math.round(pct))),
        label: this.t('ota_prog_step_' + step),
        target: String(pr.target_version || this.state.github_updater?.remote_version || '')
      };
    },
    isEveningKofi() {
      return this.kofiHour >= 18 || this.kofiHour < 5;
    },
    kofiIconName() {
      return this.isEveningKofi ? 'beer' : 'coffee';
    },
    kofiBtnText() {
      return this.isEveningKofi ? this.t('support_btn_beer') : this.t('support_btn_coffee');
    },
    kofiTooltip() {
      return this.isEveningKofi ? this.t('support_tip_beer') : this.t('support_tip_coffee');
    },
    kofiResolvedUrl() {
      return this.state?.kofi_url || this.kofiUrl || 'https://ko-fi.com/maseklab';
    },
    // Stav clusteru pro okénko v logu (stejná pravidla jako dřívější tečka u „HB Manager“).
    logoPendingApprovals() {
      return ((((this.state || {}).security || {}).workers || {}).entries || []).filter(r => r.status === 'pending').length;
    },
    // Důvod oranžového stavu (pro popisek loga); '' = žádný
    logoWarnKey() {
      if (this.logoPendingApprovals > 0) return 'logo_st_warn_pending';
      if (Boolean(this.state?.output_storage?.is_low_space) || (this.totalWaitingDiskCount > 0)) return 'logo_st_warn_disk';
      if (Boolean(this.state?.maintenance_mode) || !this.isClusterIntakeActive) return 'logo_st_warn_intake';
      if (this.totalFrozenActiveCount > 0) return 'logo_st_warn_paused';
      return '';
    },
    logoUpdateKind() {
      // fialová = aktualizace (dohodnutá barva stavů): Manager nebo workery mají novou verzi
      if (this.state.github_updater?.update_available) return 'mgr';
      if (this.outdatedWorkersCount > 0) return 'wk';
      return '';
    },
    // Manager právě naběhl (2.16.0-dev.4): workery se hlásí do několika sekund – do té doby „žádný worker online“ není
    // chyba (logo modře „Workery se připojují…“), jinak by po každém restartu nebo aktualizaci blikalo červeně
    logoWorkersConnecting() {
      const up = Number(this.state?.manager_uptime_s);
      const grace = Number(this.state?.workers_connect_grace_s || 60);
      return Number.isFinite(up) && up < grace && this.onlineWorkers.length === 0;
    },
    // Důvody červeného stavu (popisek loga i favicona): chybné úlohy, chybějící nástroje, úlohy čekají bez workeru
    logoErrReasons() {
      const out = [];
      const remJobs = this.totalActiveCount + this.totalWaitingCount + this.totalWaitingDiskAll;
      if (this.errorCount > 0) out.push(this.t('logo_st_err_jobs', this.errorCount));
      if ((this.missingBinariesCount > 0) && !this.toolsetDownloading) out.push(this.t('logo_st_err_tools'));
      if (this.onlineWorkers.length === 0 && remJobs > 0 && !this.logoWorkersConnecting) out.push(this.t('logo_st_err_nowk', remJobs));
      return out;
    },
    logoStatus() {
      if (this.otaActive) return 'updating';
      // chybějící nástroje nejsou chyba, dokud je Manager právě stahuje (první spuštění, nová sada)
      if (this.logoErrReasons.length) return 'err';
      if (this.logoWorkersConnecting && (this.totalWaitingCount + this.totalActiveCount) > 0) return 'connecting';
      if (this.toolsetDownloading) return 'building';
      if (this.logoWarnKey) return 'warn';
      if (this.logoUpdateKind) return 'upd';
      if (this.totalActiveCount > 0) return 'run';
      return 'idle';
    },
    logoClasses() {
      const st = this.logoStatus;
      return ['hb-logo-st-' + st, (this.logoMotion === 'on' && st === 'run') ? 'hb-logo-breathe' : '', (this.logoMotion !== 'off' && this.logoFx) ? 'hb-logo-fx-' + this.logoFx : '',
        (this.logoMotion !== 'off' && this.logoHovered) ? 'hb-logo-hover' : ''];
    },
    logoTitle() {
      const st = this.logoStatus;
      let txt = st === 'run' ? this.t('logo_st_run', this.totalActiveCount) : this.t('logo_st_' + st);
      if (st === 'warn' && this.logoWarnKey) txt = this.t(this.logoWarnKey, this.logoPendingApprovals);
      if (st === 'upd') txt = this.logoUpdateKind === 'mgr'
        ? this.t('logo_st_upd_mgr', this.state.github_updater?.remote_version || '?')
        : this.t('logo_st_upd_wk', this.outdatedWorkersCount);
      if (st === 'upd' && this.totalActiveCount > 0) txt += '\n' + this.t('logo_st_run', this.totalActiveCount);
      if (st === 'err' && this.logoErrReasons.length) txt += '\n' + this.logoErrReasons.map(r => '• ' + r).join('\n');
      return txt + '\n' + this.t('w_title_ecosystem_tip');
    },
    smbAccountConfigured() {
      return Boolean((this.state?.settings?.smb_username || '').trim());
    },
    smbAccountSummary() {
      const u = (this.state?.settings?.smb_username || '').trim();
      if (!u) return this.t('set_smb_account_unset');
      return `${this.t('set_smb_account_set')} (${u})`;
    },
    anyToolNeedsUpdate() {
      return Boolean(this.state.toolset?.update_available);
    },
    navTabGroups() {
      const qLen = (this.state.queue || []).length;
      const onLen = this.onlineWorkers.length;
      const compLen = this.state.analytics?.completed_count || this.historyList.length || 0;
      const outLen = this.outdatedWorkersCount;
      const ghUpd = Boolean(this.state.github_updater?.update_available);
      const binUpd = this.anyToolNeedsUpdate;
      const setBadge = this.toolsetDownloading ? '' : ((this.missingBinariesCount > 0 || ghUpd) ? '!' : (binUpd ? '↑' : ''));
      const setCls = this.missingBinariesCount > 0 ? 'bg-rose-600 text-white hb-sync-pulse' : 'bg-violet-600 text-white hb-sync-pulse';
      const setIconCls = this.toolsetDownloading ? 'text-sky-400 hb-sync-pulse' : '';
      const monBadge = binUpd ? `${onLen} ↑` : (onLen > 0 ? String(onLen) : '');
      const monCls = binUpd ? 'bg-violet-600 text-white hb-sync-pulse' : 'bg-emerald-600 text-white';

      return [
        [
          // pořadí práce (2.16.0-dev.13, autor 11. 12.): Příprava → Fronta → Dokončené
          { id: 'prep', label: this.t('tab_prep'), icon: 'film', badgeText: this.prepActiveCount > 0 ? String(this.prepActiveCount) : '', badgeCls: 'bg-sky-600 text-white hb-sync-pulse', beta: true },
          { id: 'queue', label: this.t('tab_queue'), icon: 'list', badgeText: qLen > 0 ? String(qLen) : '', badgeCls: 'bg-sky-600 text-white' },
          { id: 'history', label: this.t('tab_history'), icon: 'clock', badgeText: compLen > 0 ? String(compLen) : '', badgeCls: 'bg-slate-700 text-slate-200' }
        ],
        [
          { id: 'workers', label: this.t('tab_workers'), icon: 'cpu', badgeText: outLen > 0 ? ('↑' + outLen) : (onLen > 0 ? String(onLen) : ''), badgeCls: outLen > 0 ? 'bg-violet-600 text-white hb-sync-pulse' : 'bg-emerald-700 text-white' },
          { id: 'monitoring', label: this.t('tab_monitoring'), icon: 'chart', badgeText: monBadge, badgeCls: monCls },
          { id: 'logs', label: this.t('tab_logs'), icon: 'doc', badgeText: '', badgeCls: '' }
        ],
        [
          { id: 'settings', label: this.t('tab_settings'), icon: 'cog', iconCls: setIconCls, badgeText: setBadge, badgeCls: setCls, iconOnly: true }
        ]
      ];
    },
    // ---------------------------------------------------------------- NOVÉ ÚLOHY (2.16, BETA)
    prepActiveCount() {
      return (this.prep.items || []).filter(r => PREP_ACTIVE.includes(r.status)).length;
    },
    prepAllSelected() {
      const ids = this.prepViewIds;
      if (!ids.length) return false;
      const sel = new Set(this.prepSel);
      return ids.every(i => sel.has(i));
    },
    prepSelBusy() {
      const sel = new Set(this.prepSel);
      return (this.prep.items || []).some(r => sel.has(r.id) && PREP_ACTIVE.includes(r.status));
    },
    // Během načítání cesta a O úroveň výš podle složky, která se načítá (2.16.0-dev.31) – dřív bylo O úroveň výš do
    // odpovědi Manageru zašedlé a pomalý NAS (probouzení disků) okno na 20 s zamkl
    prepPickCur() {
      const p = this.prepPicker;
      return String((p.loading ? p.target : p.rel) || '');
    },
    prepUpRel() {
      const cur = this.prepPickCur;
      if (!cur) return null;
      const i = cur.lastIndexOf('/');
      return i > 0 ? cur.slice(0, i) : '';
    },
    prepCrumbs() {
      const out = [{ name: 'Inputs', rel: '' }];
      let acc = '';
      for (const part of this.prepPickCur.split('/').filter(Boolean)) {
        acc = acc ? (acc + '/' + part) : part;
        out.push({ name: part, rel: acc });
      }
      return out;
    },
    prepHbWarn() {
      const a = this.prep.hbVersion, b = this.prep.clusterHbVersion;
      if (!a) return (this.prep.loaded && !this.prep.hbPending) ? this.t('prep_hb_missing') : '';
      return (b && a !== b) ? this.t('prep_hb_differs', a, b) : '';
    },
    // Tituly disku jako MakeMKV (2.16.0-dev.5): seznam z Manageru (job_editor.titles_view)
    prepTlist() { return (this.prepDetail.src && this.prepDetail.src.tlist) || null; },
    prepTlRows() {
      const tl = this.prepTlist;
      if (!tl) return [];
      const show = this.prepDetail.showHidden;
      return (tl.titles || []).filter(x => show || !x.hidden || x.on || x.draft || (x.sent || []).length);
    },
    prepTlistHiddenN() {
      const tl = this.prepTlist;
      return tl ? (tl.titles || []).filter(x => x.hidden && !x.on && !x.draft && !(x.sent || []).length).length : 0;
    },
    prepTlistOnN() { const tl = this.prepTlist; return tl ? (tl.titles || []).filter(x => x.on).length : 0; },
    // ---------------------------------------------------------------- Nové úlohy: výběr zdrojů (2.16.0-dev.4)
    // Tabulka se sloupci Obsah / Stav / Velikost / Změněno: hledání, řazení kliknutím na záhlaví jako v tabulce Přípravy
    // (2.16.0-dev.23; směr ukazuje šipka, pamatuje si), ukázky vždy na konci
    prepPickCols() {
      return [
        { k: 'name', label: this.t('prep_picker_col_name') },
        { k: 'content', label: this.t('prep_picker_col_content') },
        { k: 'state', label: this.t('prep_picker_col_state') },
        { k: 'size', label: this.t('prep_th_size'), right: true },
        { k: 'changed', label: this.t('prep_picker_col_changed'), right: true }
      ];
    },
    prepPickerRows() {
      const p = this.prepPicker;
      const q = String(p.q || '').trim().toLowerCase();
      const rows = [];
      for (const d of p.dirs || []) rows.push({ src: d, isDir: true, kindRow: this.prepPickRowKind(d) });
      for (const f of p.files || []) rows.push({ src: f, isDir: false, kindRow: f.sample ? 'sample' : (f.kind === 'iso' ? 'disc' : 'film') });
      let out = q ? rows.filter(r => r.src.name.toLowerCase().includes(q)) : rows;
      if (p.filter && p.filter !== 'all') out = out.filter(r => r.kindRow !== 'sample' && this.prepPickIn(r, p.filter));
      const txt = (a, b) => String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: 'base' });
      const val = {
        content: r => this.prepPickContentKey(r),
        state: r => [this.prepPickStateKey(r)],
        size: r => { const n = Number(r.isDir ? (r.src.info && r.src.info.size) : r.src.size); return n ? [n] : null; },
        changed: r => (Number(r.src.mtime) ? [Number(r.src.mtime)] : null)
      }[p.sort];
      const dir = p.dir === 'asc' ? 1 : -1;
      const cmp = (x, y) => {
        for (let i = 0; i < x.length; i++) {
          const c = typeof x[i] === 'number' ? x[i] - y[i] : txt(x[i], y[i]);
          if (c) return c;
        }
        return 0;
      };
      out = out.map(r => ({ r, v: val ? val(r) : [r.src.name] }));
      // co se ještě neví (velikost a obsah složky se počítají na pozadí), je vždy dole; shodné hodnoty podle názvu
      out.sort((a, b) => ((a.v === null) - (b.v === null)) || (a.v && b.v && dir * cmp(a.v, b.v)) || txt(a.r.src.name, b.r.src.name));
      out = out.map(x => x.r);
      return out.filter(r => r.kindRow !== 'sample').concat(out.filter(r => r.kindRow === 'sample'));
    },
    // co jde vybrat: bez ukázek a bez zdrojů, které už v Přípravě jsou (2.19.0-dev.4)
    prepPickFound() { return this.prepPickerRows.filter(r => r.kindRow !== 'sample' && !this.prepPickListed(r)).map(r => r.src.rel); },
    // Štítky nad seznamem (2.19.0-dev.4): kolik zdrojů složky ještě není přidaných, kolik je v Přípravě, ve frontě a převedených
    prepPickChips() {
      const p = this.prepPicker, c = { all: 0, new: 0, l: 0, q: 0, d: 0 };
      for (const [list, isDir] of [[p.dirs, true], [p.files, false]]) for (const x of list || []) {
        const r = { src: x, isDir, kindRow: isDir ? this.prepPickRowKind(x) : (x.sample ? 'sample' : (x.kind === 'iso' ? 'disc' : 'film')) };
        if (r.kindRow === 'sample') continue;
        c.all += 1;
        for (const k of ['new', 'l', 'q', 'd']) if (this.prepPickIn(r, k)) c[k] += 1;
      }
      return [{ k: 'all', label: this.t('prep_pick_f_all'), cls: 'sky' }, { k: 'new', label: this.t('prep_pick_f_new'), cls: 'slate' }, { k: 'l', label: this.t('prep_pick_f_listed'), cls: 'emerald' },
        { k: 'q', label: this.t('prep_pick_f_queued'), cls: 'sky' }, { k: 'd', label: this.t('prep_pick_f_done'), cls: 'emerald' }]
        .filter(x => ['all', 'new'].includes(x.k) || c[x.k] || p.filter === x.k).map(x => ({ ...x, n: c[x.k] }));
    },
    prepPickAllOn() {
      const sel = new Set(this.prepPicker.sel);
      return this.prepPickFound.length > 0 && this.prepPickFound.every(x => sel.has(x));
    },
    prepPickAllCount() {
      // kolik filmů a disků přidá „Přidat vše v této složce“ (složky se počítají na pozadí – dokud nejsou, „…“)
      let n = 0, pending = false;
      for (const r of this.prepPickerRows) {
        if (r.kindRow === 'sample' || this.prepPickListed(r)) continue;      // co už v Přípravě je, se podruhé nepřidá (2.19.0-dev.4)
        if (!r.isDir || r.src.kind) { n += 1; continue; }
        const i = r.src.info;
        if (!i) { pending = true; continue; }
        n += Math.max(0, Number(i.videos || 0) + Number(i.isos || 0) + Number(i.n_discs || 0) - Number(r.src.listed_inside || 0));
      }
      return pending ? (n ? n + '+' : '…') : String(n);
    },
    // ---------------------------------------------------------------- Nové úlohy: seznam (2.16.0-dev.4)
    // Stav práce počítá Manager (prep.source_state); web jen filtruje, řadí a skládá seriály do skupin
    // Hledání textem (2.16.0-dev.7): všechna slova musí být v názvu filmu, roku, seriálu a dílu, názvu souboru / složky,
    // cestě v Inputs nebo v názvu výstupu úlohy – bez ohledu na velká písmena a diakritiku. Počty u STAV jsou z nalezených.
    prepQWords() {
      const q = this.prepNorm(this.prepQLive);
      return q ? q.split(/\s+/).filter(Boolean) : [];
    },
    prepQItems() {
      const items = this.prep.items || [];
      const w = this.prepQWords;
      if (!w.length) return items;
      return items.filter(r => { const h = this.prepHay(r); return w.every(x => h.includes(x)); });
    },
    // 2.16.0-dev.15 (P4, P5, N8): všechny úlohy zdroje – rozpracované i odeslané (Ve frontě, Převádí se, Převedeno,
    // Chyba). Strom zdroje je ukazuje vždy (dřív odeslaná úloha zmizela a strom se rozpadl), stav po úlohách.
    prepJobsMap() {
      const ordV = { main: 0, episode: 1, cut: 2, '1080p': 3, extra: 4 };
      const out = {};
      for (const r of (this.prep.items || [])) {
        const all = (r.jobs || []).map(j => Object.assign({ kind: 'draft' }, j))
          .concat((r.sent || []).map(x => Object.assign({ kind: 'sent' }, x)));
        all.sort((a, b) => ((ordV[a.variant] ?? 5) - (ordV[b.variant] ?? 5))
          || (((a.episode || {}).e || 0) - ((b.episode || {}).e || 0)) || (a.draft - b.draft));
        out[r.id] = all;
      }
      return out;
    },
    // Ve frontě × Převádí se (2.16.0-dev.28): podle stavu Fronty, který přichází po pár vteřinách – seznam Přípravy se
    // obnovuje méně často. Klíč je text, ať se seznam nepřekresluje, dokud se nic nezmění.
    prepQueueKey() { return (this.state.queue || []).map(j => j.id + (RUNNING_STATES.includes(j.status) ? 'r' : '')).join(','); },
    prepQueueRun() {
      const m = new Map();
      for (const x of this.prepQueueKey.split(',')) if (x) m.set(parseInt(x, 10), x.endsWith('r'));
      return m;
    },
    // Co se v Přípravě právě děje (2.20.0-dev.17, podnět autora 1. 1. 2027): každý zdroj, na kterém se pracuje nebo který čeká, → { what, run, f, w }.
    // what: read = načítání, titles = tituly disku, grain = měření zrna, roles = porovnání zvuku, size = velikost na ukázkách; f = podíl 0–1,
    // null = neví se; w = worker
    prepBusy() {
      const out = new Map(), L = this.prep.live || {}, G = this.prep.grain || {}, R = this.prep.roles || {}, Z = this.prep.size || {};
      const of = (what, x) => ({ what, run: Boolean(x) && x.st !== 'wait', f: x && x.f > 0 ? x.f : null, w: (x && x.w) || '' });
      for (const r of (this.prep.items || [])) {
        const lv = L[String(r.id)];
        let b = null;
        if (lv || ((r.state || {}).k) === 'loading') {
          const sv = (lv || {}).svc || {};
          b = { what: lv && (lv.phase === 'title' || lv.n > 1) ? 'titles' : 'read', run: Boolean(lv) && !['wait', 'queue'].includes(sv.state), f: (((lv || {}).progress) || {}).frac || null, w: sv.worker || '' };
        } else {
          for (const j of (r.jobs || [])) {
            const k = r.id + ':' + (j.title || 1), g = G[k], o = R[k];
            const y = this.prepMeasuring(j) || (g && g.st !== 'wait') ? of('grain', g) : o && (j.hold === 'roles' || o.st !== 'wait') ? of('roles', o) : Z[k] ? of('size', Z[k]) : null;
            if (y && (!b || (y.run && !b.run))) b = y;
          }
        }
        if (b) out.set(r.id, b);
      }
      return out;
    },
    // … a souhrn nad tabulkou: na čem se pracuje, kolik čeká a kolik z té dávky už je hotové
    prepNow() {
      if (!this.prepBusy.size) return null;
      const byId = new Map((this.prep.items || []).map(r => [r.id, r])), run = [];
      let sum = 0;
      for (const [id, b] of this.prepBusy) if (b.run) { run.push({ id, ...b, name: this.prepFilmTitle(byId.get(id)) }); sum += b.f || 0; }
      const all = new Set([...this.prepBatch.filter(i => byId.has(i)), ...this.prepBusy.keys()]), done = all.size - this.prepBusy.size;
      return { run: run.slice(0, 8), more: Math.max(0, run.length - 8), few: Math.max(0, run.length - 3), wait: this.prepBusy.size - run.length, done, n: all.size, f: (done + sum) / all.size };
    },
    // Stavy, pod kterými zdroj najde filtr STAV: stav zdroje a k tomu stavy jeho úloh (zdroj s díly ve frontě
    // a dalšími připravenými je ve filtru Ve frontě i Připraveno); nenalezený zdroj jen pod Nenalezené (jeho
    // rozpracované úlohy do fronty nejdou)
    prepRowKinds() {
      const out = {};
      for (const r of (this.prep.items || [])) {
        const k0 = (r.state && r.state.k) || 'loading';
        const ks = new Set(k0 === 'queued' ? this.prepQueuedKinds(r) : k0 === 'ready' && (this.prepJobsMap[r.id] || []).length ? [] : [k0]);
        if (k0 === 'missing') { out[r.id] = ks; continue; }
        for (const j of (this.prepJobsMap[r.id] || [])) {
          if (j.kind === 'draft') ks.add(this.prepJobK(j));
          else ks.add(j.k === 'failed' ? 'queued_err' : this.prepSentKind(j));
        }
        out[r.id] = ks;
      }
      return out;
    },
    prepCounts() {
      const c = { all: 0, review: 0, measure: 0, ready: 0, queued: 0, running: 0, done: 0, missing: 0, loading: 0, error: 0 };
      for (const r of this.prepQItems) {
        c.all += 1;
        for (const k of (this.prepRowKinds[r.id] || [(r.state && r.state.k) || 'loading'])) if (k in c && k !== 'all') c[k] += 1;
      }
      return c;
    },
    prepChips() {
      const c = this.prepCounts;
      const all = [
        { k: 'all', label: this.t('prep_f_all'), cls: 'sky' },
        { k: 'review', label: this.t('prep_f_review'), cls: 'amber' },
        { k: 'measure', label: this.t('prep_state_measure'), cls: 'sky' },
        { k: 'ready', label: this.t('prep_f_ready'), cls: 'slate' },
        { k: 'queued', label: this.t('prep_f_queued'), cls: 'sky' },
        { k: 'running', label: this.t('prep_f_running'), cls: 'emerald' },
        { k: 'done', label: this.t('prep_f_done'), cls: 'emerald' },
        { k: 'missing', label: this.t('prep_f_missing'), cls: 'slate' },
        { k: 'loading', label: this.t('prep_f_loading'), cls: 'sky' },
        { k: 'error', label: this.t('prep_f_error'), cls: 'rose' }
      ];
      return all.filter(x => !['loading', 'error', 'running', 'measure'].includes(x.k) || c[x.k] > 0 || this.prepFilter === x.k).map(x => ({ ...x, n: c[x.k] || 0 }));
    },
    prepCleanCounts() {
      // Uklidit platí pro celý seznam (ne jen pro nalezené hledáním)
      const c = { done: 0, missing: 0 };
      for (const r of this.prep.items || []) { const k = (r.state || {}).k; if (k in c) c[k]++; }
      return c;
    },
    prepCleanCount() { return this.prepCleanCounts.done + this.prepCleanCounts.missing; },
    prepCleanOne() {
      // v seznamu je jen jeden druh: není z čeho vybírat, tlačítko uklidí rovnou (na dvě kliknutí)
      const c = this.prepCleanCounts;
      return c.done && c.missing ? '' : (c.done ? 'done' : 'missing');
    },
    prepCleanOpts() {
      const c = this.prepCleanCounts;
      return [{ k: 'done', label: this.t('prep_f_done'), n: c.done }, { k: 'missing', label: this.t('prep_f_missing'), n: c.missing }, { k: 'both', label: this.t('prep_clean_both'), n: c.done + c.missing }];
    },
    prepCleanLabel() { return this.t(this.prepCleanOne ? 'prep_clean_btn_' + this.prepCleanOne : 'prep_clean_btn', this.prepCleanCount); },
    prepFilteredItems() {
      const f = this.prepFilter;
      const items = this.prepQItems;
      return f === 'all' ? items : items.filter(r => (this.prepRowKinds[r.id] || new Set([(r.state && r.state.k) || 'loading'])).has(f));
    },
    prepViewIds() {
      // zdroje viditelné v tabulce (filtr STAV a hledání) – „vybrat vše“ vybere jen je
      const out = [];
      for (const g of this.prepView) {
        if (g.type === 'film') out.push(g.row.id);
        else for (const r of g.rows) out.push(r.id);
      }
      return out;
    },
    // Řádky tabulky: film (a pod ním jeho úlohy), nebo skupina seriálu po sériích. Pořadí podle „Řadit“; seriál drží
    // pohromadě (díly podle série a dílu), skupina stojí na místě svého prvního dílu.
    prepCols() {
      return [
        { k: 'film', label: this.t('prep_col_film'), sort: 'name', cls: '' },
        { k: 'pic', label: this.t('prep_col_picture'), sort: 'res', cls: '' },
        { k: 'aud', label: this.t('prep_col_audio_out'), sort: '', cls: '' },
        { k: 'sub', label: this.t('prep_col_subs_out'), sort: '', cls: '' },
        { k: 'preset', label: this.t('prep_col_preset'), sort: 'preset', cls: '' },
        { k: 'out', label: this.t('prep_col_output'), sort: 'out', cls: '' },
        { k: 'st', label: this.t('prep_col_status'), sort: 'state', cls: '' }
      ];
    },
    prepSortOpts() {
      return ['added', 'name', 'year', 'size', 'res', 'preset', 'out', 'state'].map(k => ({ k, label: this.t('prep_sortk_' + k) }));
    },
    // Nastavení → Nové úlohy → tabulka „Který preset kdy“ a hranice roků (2.16.0-dev.9); Manager posílá celou tabulku
    prepTable() {
      const d = ((this.state && this.state.settings) || {}).prep_preset_table || {};
      const out = {};
      for (const r of PREP_TABLE_RES) {
        out[r] = {};
        for (const k of PREP_TABLE_KINDS) {
          const v = d[r] && typeof d[r][k] === 'string' && d[r][k] ? d[r][k] : PREP_TABLE_DEFAULT[r][k];
          out[r][k] = v;
        }
      }
      return out;
    },
    // Kodek tabulky: h265 / av1, '' = políčka jsou různě; zrno (jen AV1, sloupce s presetem Analog): player / original
    prepTableCodec() {
      const c = this.prepTableHbc.map(m => (m[1] ? 'av1' : 'h265'));
      return c.length && c.every(x => x === c[0]) ? c[0] : '';
    },
    prepTableGrain() {
      const c = this.prepTableHbc.filter(m => m[1] && m[3] === 'Analog').map(m => (m[4] ? 'original' : 'player'));
      return c.length && c.every(x => x === c[0]) ? c[0] : '';
    },
    prepTableHbc() {
      const t = this.prepTable;
      return PREP_TABLE_RES.flatMap(r => PREP_TABLE_KINDS.map(k => PREP_CODEC_RE.exec(t[r][k]))).filter(Boolean);
    },
    prepTableIsDefault() {
      const t = this.prepTable, y = this.prepYears;
      return PREP_TABLE_RES.every(r => PREP_TABLE_KINDS.every(k => t[r][k] === PREP_TABLE_DEFAULT[r][k]))
        && y.analog_until === PREP_YEARS_DEFAULT.analog_until && y.verify_until === PREP_YEARS_DEFAULT.verify_until;
    },
    prepGrain() {
      const g = this.setS.prep_grain_rules || {}, D = PREP_GRAIN_DEFAULT;
      const pick = (k, i) => (Array.isArray(g[k]) && g[k][i] !== undefined ? g[k][i] : D[k][i]);
      return { max: D.max.map((x, i) => Number(pick('max', i)) || x), kind: D.kind.map((x, i) => pick('kind', i)), rf: D.rf.map((x, i) => Number(pick('rf', i)) || 0) };
    },
    prepGrainIsDefault() { return JSON.stringify(this.prepGrain) === JSON.stringify(PREP_GRAIN_DEFAULT); },
    prepGrainRfs() { return Array.from({ length: 17 }, (_, i) => (i - 8) / 2); },
    prepYears() {
      const y = ((this.state && this.state.settings) || {}).prep_year_rules || {};
      const a = Number(y.analog_until) || PREP_YEARS_DEFAULT.analog_until;
      const v = Number(y.verify_until) || PREP_YEARS_DEFAULT.verify_until;
      return { analog_until: a, verify_until: Math.max(a, v) };
    },
    prepView() {
      const items = this.prepFilteredItems.slice();
      const key = this.prepSortKey || 'added';
      const dir = this.prepSortDir === 'asc' ? 1 : -1;
      const film = r => r.film || {};
      // S10 (REV-R2): název a čas přidání se pro každý zdroj spočítají při řazení jen jednou (dřív při každém porovnání)
      const ttlC = new Map(), addC = new Map();
      const ttl = r => {
        let v = ttlC.get(r);
        if (v === undefined) { v = String(film(r).title || r.name || '').toLowerCase(); ttlC.set(r, v); }
        return v;
      };
      const added = r => {
        let v = addC.get(r);
        if (v === undefined) { v = Date.parse(r.added_at || '') || 0; addC.set(r, v); }
        return v;
      };
      const stOrder = { review: 0, ready: 1, loading: 2, error: 3, running: 4, queued: 5, done: 6, missing: 7 };
      const stK = r => { const k = r.state?.k; return stOrder[k === 'queued' && this.prepQueuedKinds(r).includes('running') ? 'running' : k] ?? 9; };
      const byName = (a, b) => PREP_COLLATOR.compare(ttl(a), ttl(b)) || (a.id - b.id);
      const main = r => (r.info && r.info.main) || {};
      const job0 = r => this.prepAllJobs(r)[0] || {};         // i odeslaná úloha (2.16.0-dev.28, dřív jen rozpracovaná)
      const txt = (a, b) => PREP_COLLATOR.compare(String(a || ''), String(b || ''));
      // vzestupné porovnání podle klíče; směr se násobí, při shodě vždy název A–Z (stabilní pořadí)
      const asc = {
        added: (a, b) => (added(a) - added(b)) || (a.id - b.id),
        name: (a, b) => txt(ttl(a), ttl(b)),
        year: (a, b) => (Number(film(a).year) || 0) - (Number(film(b).year) || 0),
        size: (a, b) => Number(a.size || 0) - Number(b.size || 0),
        res: (a, b) => ((main(a).width || 0) * (main(a).height || 0) - (main(b).width || 0) * (main(b).height || 0)) || ((main(a).duration || 0) - (main(b).duration || 0)),
        preset: (a, b) => txt(job0(a).preset, job0(b).preset),
        out: (a, b) => txt(job0(a).out || a.name, job0(b).out || b.name),
        state: (a, b) => stK(a) - stK(b)
      };
      const cmp = asc[key] || asc.added;
      items.sort((a, b) => (dir * cmp(a, b)) || byName(a, b));
      const out = [];
      const groups = {};
      for (const r of items) {
        const f = film(r);
        if (f.show && f.ep_label) {
          const gk = 's:' + String(f.show).toLowerCase() + '|' + (f.season == null ? '' : f.season);
          let g = groups[gk];
          if (!g) {
            g = groups[gk] = { type: 'series', key: gk, skey: String(f.show).toLowerCase(), show: f.show, season: f.season, rows: [] };
            out.push(g);
          }
          g.rows.push(r);
        } else {
          out.push({ type: 'film', key: 'f' + r.id, row: r });
        }
      }
      for (const g of Object.values(groups)) {
        g.rows.sort((a, b) => ((film(a).season || 0) - (film(b).season || 0)) || ((film(a).episode || 0) - (film(b).episode || 0)) || (a.id - b.id));
      }
      // víc sérií jednoho seriálu patří k sobě (2.19.0-dev.4): na místě první z nich, podle čísla série
      const shows = {};
      for (const g of Object.values(groups)) (shows[g.skey] = shows[g.skey] || []).push(g);
      if (!Object.values(shows).some(x => x.length > 1)) return out;
      const seen = new Set();
      return out.flatMap(e => {
        if (e.type !== 'series') return [e];
        if (seen.has(e.skey)) return [];
        seen.add(e.skey);
        return shows[e.skey].sort((x, y) => ((x.season == null) - (y.season == null)) || (x.season - y.season));
      });
    },
    // Řádky k vykreslení (2.19.0-dev.4): nad víc sériemi jednoho seriálu je řádek celého seriálu. prepView zůstává bez něj –
    // výběr, počty a pořadí do fronty z něj berou každý zdroj jednou.
    prepRows() {
      const n = {}, out = [];
      for (const e of this.prepView) if (e.type === 'series') n[e.skey] = (n[e.skey] || 0) + 1;
      let show = null;
      for (const e of this.prepView) {
        if (e.type !== 'series' || n[e.skey] < 2) { show = null; out.push(e); continue; }
        if (!show || show.skey !== e.skey) {
          show = { type: 'show', key: 'w:' + e.skey, skey: e.skey, show: e.show, season: null, seasons: 0, rows: [] };
          out.push(show);
        }
        show.seasons += 1;
        show.rows.push(...e.rows);
        if (!this.prepShutShows[show.key]) out.push({ ...e, sub: true, last: show.seasons === n[e.skey] });
      }
      return out;
    },
    // Rozpracované úlohy vybraných zdrojů v pořadí tabulky (Do fronty, počet na tlačítku)
    prepSelDrafts() {
      return this.prepSelJobRows.filter(j => j.k === 'ready').map(j => j.draft);
    },
    // Vybrané úlohy (2.16.0-dev.11): zaškrtnutý zdroj = všechny jeho úlohy, k tomu jednotlivě zaškrtnuté úlohy
    prepSelJobRows() {
      // úlohy vybraných zdrojů a jednotlivě vybrané úlohy: nejdřív v pořadí tabulky, pak vybrané zdroje schované
      // filtrem (lišta je ukáže jako „+ N skryté“ a akce se jich týkají – 2.16.0-dev.15, P18)
      const sel = new Set(this.prepSel), jobs = new Set(this.prepSelJobs);
      const out = [], seen = new Set();
      const add = (r) => {
        if (seen.has(r.id)) return;
        seen.add(r.id);
        for (const j of r.jobs || []) if (sel.has(r.id) || jobs.has(j.draft)) out.push(j);
      };
      for (const e of this.prepView) for (const r of (e.type === 'series' ? e.rows : [e.row])) add(r);
      for (const r of (this.prep.items || [])) if (sel.has(r.id) || (r.jobs || []).some(j => jobs.has(j.draft))) add(r);
      return out;
    },
    prepSelJobIds() { return this.prepSelJobRows.map(j => j.draft); },
    // Kolik místa zaberou vybrané úlohy dohromady (2.20.0-dev.19). Chyby jednotlivých odhadů se zčásti vyruší, zčásti jsou společné (podíl 0,3).
    prepSelSize() {
      const s = { n: 0, b: 0, src: 0, m: 0 }, up = [], dn = [];
      for (const j of this.prepSelJobRows) {
        const e = this.prepEstOf(j);
        if (!e || !e.b) continue;
        s.n++; s.b += e.b; s.src = e.src > 0 && s.src >= 0 ? s.src + e.src : -1; s.m += e.m && !e.nr ? 1 : 0;
        up.push(Math.max(0, e.hi - e.b)); dn.push(Math.max(0, e.b - e.lo));
      }
      if (!s.n) return null;
      const both = l => Math.sqrt(0.7 * l.reduce((a, x) => a + x * x, 0) + 0.3 * l.reduce((a, x) => a + x, 0) ** 2);
      const free = Number((this.state.output_storage || {}).free_gb) || 0, tip = [this.t('prep_sel_size_tip', ...this.estGb2(s.b - both(dn), s.b + both(up)))];
      const over = free > 0 && s.b > free * 1024 ** 3;
      if (s.m) tip.push(this.t('prep_sel_size_m', s.m, s.n));
      if (this.prepSelJobRows.length > s.n) tip.push(this.t('prep_sel_size_no', this.prepSelJobRows.length - s.n));
      if (free > 0) tip.push(this.t('prep_sel_size_free', this.estGb(free * 1024 ** 3)));
      return { text: '≈ ' + this.estGb(s.b) + (s.src > 0 ? ' ' + this.t('prep_sel_size_of', this.estGb(s.src)) : ''), tip: tip.join('\n'), over };
    },
    prepSelSizing() {
      const sel = new Set(this.prepSelJobRows), Z = this.prep.size || {};
      return (this.prep.items || []).some(r => (r.jobs || []).some(j => sel.has(j) && Z[r.id + ':' + (j.title || 1)]));
    },
    // S10 (2.16.0-dev.16, REV-R1): výběr jako množiny – zaškrtnutí v řádku bez procházení celého výběru (stovky zdrojů)
    prepSelSet() { return new Set(this.prepSel); },
    prepSelJobsSet() { return new Set(this.prepSelJobs); },
    // Společné skupiny nabídky presetu ve sloupci Preset (oblíbené, HB Cluster, z tabulky „Který preset kdy“); skupinu
    // „současný preset“ přidá prepPresetMenu podle úlohy (mezipaměť cur platí do příští změny presetů nebo Nastavení)
    prepPresetMenuBase() {
      const items = this.presets.items || [];
      const byKey = Object.fromEntries(items.map(p => [p.key, p]));
      const seen = new Set(), groups = [];
      const grp = (label, keys) => {
        const it = [];
        for (const k of keys) if (byKey[k] && !seen.has(k)) { seen.add(k); it.push(byKey[k]); }
        if (it.length) groups.push({ label, items: it });
      };
      grp(this.t('prep_preset_grp_fav'), Object.keys((this.state.settings && this.state.settings.prep_preset_favs) || {}));
      grp('HB Cluster', items.filter(p => p.kind === 'hbc' && p.set !== 'av1').map(p => p.key));
      grp('HB Cluster AV1', items.filter(p => p.kind === 'hbc' && p.set === 'av1').map(p => p.key));
      const tbl = this.prepTable || {};
      grp(this.t('prep_preset_grp_table'), Object.values(tbl).flatMap(r => Object.values(r || {})).filter(k => k && k !== 'manual'));
      this.t('prep_preset_grp_cur');          // závislost na jazyku i pro skupinu „současný preset“
      return { byKey, seen, groups, cur: new Map() };
    },
    // hodnoty pro lištu výběru (P8): u vybraných zdrojů film a verze, k tomu jednotlivě vybrané úlohy
    prepSelVals() {
      const sel = new Set(this.prepSel), jobs = new Set(this.prepSelJobs), out = [];
      for (const r of (this.prep.items || [])) {
        if (sel.has(r.id)) out.push(...this.prepFilmJobs(r.jobs || []));
        for (const j of r.jobs || []) if (jobs.has(j.draft) && !(sel.has(r.id) && j.variant !== 'extra')) out.push(j);
      }
      return this.prepScopeVals(out);
    },
    // Koš v liště (2.17.0-dev.13): celé vybrané zdroje a k tomu jednotlivě vybrané úlohy ostatních zdrojů
    prepSelLoose() {
      const sel = new Set(this.prepSel), own = new Set();
      for (const r of (this.prep.items || [])) if (sel.has(r.id)) for (const j of r.jobs || []) own.add(j.draft);
      return this.prepSelJobs.filter(d => !own.has(d));
    },
    prepRemoveText() {
      if (this.prepSel.length || !this.prepSelLoose.length) return this.t('prep_remove_btn');
      return this.prepSelLoose.length > 1 ? this.t('prep_remove_jobs_btn', this.prepSelLoose.length) : this.t('prep_remove_job_btn');
    },
    prepSelAny() { return this.prepSel.length > 0 || this.prepSelJobs.length > 0; },
    // 2.16.0-dev.17 (N3): posuvník RF v okénku – doprava vyšší kvalita (nižší RF) jako editor a HandBrake
    rfPopSlider: {
      get() { return RF_POP_MIN + RF_POP_MAX - Number(this.rfPop.v || 0); },
      set(x) { this.rfPop.v = Math.round((RF_POP_MIN + RF_POP_MAX - Number(x)) * 2) / 2; }
    },
    rfPopMin() { return RF_POP_MIN; },
    rfPopMax() { return RF_POP_MAX; },
    meRfSlider() { const v = this.meVal('quality'); return RF_POP_MIN + RF_POP_MAX - Number(v === '' || v == null || v === 'bitrate' ? this.meRfMid() : v); },
    // 2.16.0-dev.17 (N1): pole, na která uživatel v Upravit vybrané sáhl (pro souhrn v patičce)
    meChanged() {
      const s = this.me.set || {};
      const out = ME_FIELDS.filter(k => k in s).map(k => this.t('me_f_' + k));
      for (const k of ME_ADDONS) if (s['ad_' + k] !== undefined) out.push(this.t('ed_addon_' + k));
      if (s.rules) out.push(this.t('me_f_rules'));
      if (s.reviewed) out.push(this.t('me_f_reviewed'));
      return out;
    },
    meEncPresets() {
      const enc = (this.me.f.encoder || {}).v;
      const e = enc && this.edOpts && (this.edOpts.video || []).find(x => x.id === enc);
      return (e && e.presets) || [];
    },
    dupDeleteCount() {
      // kolik úloh smaže „Smazat duplicity“ (v každé skupině zůstane jedna)
      const n = (gs) => (gs || []).reduce((a, g) => a + Math.max(0, (g || []).length - 1), 0);
      return n(this.dupModal.exact) + (this.dupModal.includeDiff ? n(this.dupModal.diff) : 0);
    },
    prepSelReviewable() {
      // vybrané úlohy Zkontrolovat, které jde poslat „Přesto do fronty“ (R13) – bez vážných důvodů (bez presetu…)
      return this.prepSelJobRows.filter(j => j.k === 'review' && !(j.reasons || []).some(r => PREP_HARD_REVIEW.includes(r.code))).map(j => j.draft);
    },
    // Editor: na kterých záložkách se úloha liší od presetu nebo je co zkontrolovat
    edTabFlags() {
      const out = {};
      for (const k of (this.ed.m && this.ed.m.modified) || []) {
        const tab = ED_MOD_TAB[k];
        if (tab) out[tab] = 'mod';
      }
      if (this.edInterlaced && !Number(this.ed.task?.DeinterlaceFilter)) out.filters = 'warn';
      if (this.edAnamWarn) out.dimensions = 'warn';
      return out;
    },
    // dvojice s barvou (i po sloučení – stejná barva před i po); dráhy závorek jen když nejsou sloučené
    edDtsPairsAll() {
      const PAL = this.themeNow === 'light' ? ['#6d28d9', '#0369a1', '#be185d', '#0f766e', '#a16207', '#c2410c'] : ['#a78bfa', '#38bdf8', '#f472b6', '#2dd4bf', '#facc15', '#fb923c'];
      return ((this.ed.m?.dts?.pairs) || []).filter(p => p.full != null)
        .map(p => ({ a: Math.min(p.index, p.full), b: Math.max(p.index, p.full), core: p.index, full: p.full }))
        .sort((x, y) => (x.a - y.a) || (y.b - x.b))
        .map((p, k) => ({ ...p, k, color: PAL[k % PAL.length] }));
    },
    edDtsSrc() { return (this.ed.m && this.ed.m.dts && this.ed.m.dts.src) || {}; },
    edDtsLanes() {
      if (this.ed.dtsMode === 'merge') return [];
      const ps = this.edDtsPairsAll;
      const laneEnd = [];
      return ps.map(p => {
        let lane = laneEnd.findIndex(e => e < p.a);           // volná dráha = předchozí závorka v ní už skončila
        if (lane < 0) { lane = laneEnd.length; laneEnd.push(p.b); } else laneEnd[lane] = p.b;
        return { ...p, lane };
      });
    },
    edDtsGutW() { const n = this.edDtsLanes.reduce((m, p) => Math.max(m, p.lane + 1), 0); return (0.9 + Math.max(0, n - 1) * 1.15 + 1.6) + 'em'; },
    edVideoShort() {
      const t = this.ed.task || {};
      return this.edVideoRateText();
    },
    // Souhrn: zvuk jako štítky „ces · DTS-HD MA 7.1 → passthru“ (sloučené jádro se nepočítá)
    edSumAudio() {
      const out = [];
      (this.ed.task.AudioTracks || []).forEach((a, i) => {
        if (this.edAudioHidden(i)) return;
        const s = this.edAudioSrcTrack(a);
        const m = String(s.Description || '').match(/\(([^,()]+?)(?:,\s*([\d.]+)\s*ch)?(?:,|\))/) || [];
        const src = [s.LanguageCode || 'und', m[1] || '', m[2] || ''].filter(Boolean).join(' ');
        const pass = this.edAudioIsPass(a);
        const merged = this.edDtsState(i) === 'in';
        let dst = pass ? this.t('prep_audio_copy') : (((a.Encoder && a.Encoder.DisplayName) || '') + (a.Bitrate ? ' ' + a.Bitrate : ''));
        // 2.16.0-dev.14: LPCM 1:1 a záložní AC3 (doplňky HB Clusteru) i v Souhrnu
        if (this.edIsPcm(a) && this.edTrackRole(a) !== 'ac3' && pass) {
          const r = this.edLpcmResult(a, i);
          dst = this.edLpcmMode(a) === 'keep' ? this.t('prep_audio_lpcm_keep') : (r || dst);
        }
        if (this.edTrackRole(a) === 'ac3') dst += ' · ' + this.t('prep_audio_fb');
        if (this.edAfOf(a).length && !this.edAudioIsPass(a)) dst += ' · ' + this.t('ed_af_sum', this.edAfOf(a).length);
        // „+ jádro uvnitř“ jako v Přípravě a v detailu úlohy (2.16.0-dev.31, dřív „+ Core“)
        out.push({ k: 'a' + i, n: this.edAudioNo(i), text: src + (merged ? ' ' + this.t('prep_audio_core_merged') : '') + ' → ' + dst, merged });
      });
      return out;
    },
    edActiveFilters() {
      const t = this.ed.task || {};
      const on = [];
      const k = (o) => this.edFilterKey(o);
      if (Number(t.Detelecine)) on.push(this.t('ed_flt_detelecine'));
      if (Number(t.DeinterlaceFilter)) on.push(this.t('ed_flt_deint') + ' (' + ['', 'Yadif', 'Decomb', 'Bwdif'][Number(t.DeinterlaceFilter)] + ')');
      if (Number(t.Denoise)) on.push(this.t('ed_flt_denoise') + ' (' + ({ 1: 'HQDN3D', 2: 'NLMeans', 3: 'BM3D' }[Number(t.Denoise)] || 'HQDN3D') + ')');
      if (k(t.DebandPreset) && k(t.DebandPreset) !== 'off') on.push(this.t('ed_flt_deband'));
      if (k(t.ChromaSmooth) && k(t.ChromaSmooth) !== 'off') on.push(this.t('ed_flt_chroma'));
      if (Number(t.Sharpen)) on.push(this.t('ed_flt_sharpen'));
      if (k(t.DeblockPreset) && k(t.DeblockPreset) !== 'off') on.push(this.t('ed_flt_deblock'));
      if (k(t.Colourspace) && k(t.Colourspace) !== 'off') on.push(this.t('ed_flt_colourspace'));
      if (t.Grayscale) on.push(this.t('ed_flt_grayscale'));
      return on;
    },
    edModifiedText() {
      const m = (this.ed.m && this.ed.m.modified) || [];
      return [...new Set(m.map(k => this.t('ed_mod_' + k) !== 'ed_mod_' + k ? this.t('ed_mod_' + k) : k))].join(', ');
    },
    ppGroupsView() {
      const q = String(this.ppSearch || '').trim().toLowerCase();
      return this.edPresetGroups.map(g => ({ ...g, hb: g.items.some(p => p.kind === 'hb'),
        items: q ? g.items.filter(p => (p.name + ' ' + (p.encoder || '')).toLowerCase().includes(q)) : g.items }))
        .filter(g => g.items.length);
    },
    // Jednorázový tip pro aktuální záložku (nejvýš jeden najednou)
    activeTip() {
      const byTab = { queue: 'queue_add', workers: 'workers_stop', history: 'history_menu', monitoring: 'monitoring_ip' };
      const id = byTab[this.activeTab];
      if (!id || (this.tipsSeen || []).includes(id)) return '';
      if (id === 'monitoring_ip' && !(this.state.workers || []).some(w => this.workerIpInfo(w).ip)) return '';
      return id;
    },
    // Mobil: spodní lišta = Fronta, Dokončené, Workery, Monitoring + „Více“ (Hledání, Živé logy, Nastavení)
    historySortOptions() {
      return [
        { k: 'completed_at', label: this.t('hist_col_completed') },
        { k: 'id', label: 'ID' },
        { k: 'worker_name', label: 'Worker' },
        { k: 'original_filename', label: this.t('hist_col_movie') },
        { k: 'res_out', label: this.t('hist_col_res') },
        { k: 'video_duration_sec', label: this.t('hist_col_len') },
        { k: 'duration_sec', label: this.t('hist_col_enc_time') },
        { k: 'saved_bytes', label: this.t('hist_col_br_size') }
      ];
    },
    secInfo() { return this.state.security || {}; },
    secNames() { return { allowed: [], fixed: [], waiting: [], any: false, ...(this.secInfo.names || {}) }; },
    secNamesShow() { const n = this.secNames; return this.setAdv || n.any || n.waiting.length + n.allowed.length + n.fixed.length > 0; },
    secNetSummary() {
      const s = this.secInfo, on = this.t('sec_ov_on').toLowerCase(), off = this.t('sec_ov_off').toLowerCase();
      return [
        `${this.t('sec_net_home')}: ${s.home_bypass ? on : off}`,
        `${this.t('sec_net_proxy')}: ${s.behind_proxy ? on : off}`,
        `${this.t('sec_net_stats')}: ${s.public_stats !== false ? on : off}`
      ].join(' · ');
    },
    secWk() { return this.secInfo.workers || { approval: false, auto_until: 0, entries: [] }; },
    secWkPending() { return (this.secWk.entries || []).filter(r => r.status === 'pending'); },
    // workery navázané na jiný Manager (hlásí se, ale odpovědi tohoto Manageru nepřijmou)
    wkBoundElsewhere() { return Array.isArray(this.state.workers_bound_elsewhere) ? this.state.workers_bound_elsewhere : []; },
    wkNameClash() { return Array.isArray(this.state.workers_name_clash) ? this.state.workers_name_clash : []; },
    secWkOthers() { return (this.secWk.entries || []).filter(r => r.status !== 'pending'); },
    secAutoLeft() {
      // počet zbývajících minut okna „Schvalovat automaticky“ (přepočet s každým stavem z Manageru)
      void this.state;
      const until = Number(this.secWk.auto_until || 0) * 1000;
      return until > Date.now() ? Math.max(1, Math.ceil((until - Date.now()) / 60000)) : 0;
    },
    // Zabezpečení krok 2 (fáze A): které workery už posílají svůj klíč
    secWorkerKeyRows() {
      const keys = this.secWk.entries || [];
      return (this.state.workers || []).map(w => {
        const k = keys.filter(x => x.name === w.worker_name).sort((a, b) => (b.last_seen || 0) - (a.last_seen || 0))[0];
        return { name: w.worker_name, hasKey: !!k, lastSeen: k ? k.last_seen : 0, version: w.version || '' };
      }).sort((a, b) => a.name.localeCompare(b.name));
    },
    // ---------------------------------------------------------------- EDITOR ÚLOHY A PRESETY (2.16.0-dev.3)
    edSti() { return (this.ed.m && this.ed.m.item && this.ed.m.item.SourceTitleInfo) || {}; },
    edDurationS() {
      const h = this.edSti.HBC || {};
      if (Number(h.DurationS) > 0) return Number(h.DurationS);
      const p = String(this.edSti.Duration || '').split(':').map(Number);
      return p.length === 3 ? (p[0] * 3600 + p[1] * 60 + p[2]) : 0;
    },
    // Náhledy v editoru (2.16.0-dev.7): 10 snímků zdroje, ořez se kreslí přes snímek (procenta rozměru zdroje)
    edFrames() { return ((this.ed.fr || {}).frames || []).filter(f => f.url); },
    // 2.16.0-dev.17 (N4): snímek Po převodu pro „přizpůsobit oknu“ je připravený
    edBigReady() { const b = this.ed.fr.big; return Boolean(b && b.state === 'ready' && b.url && b.view !== 'source' && b.i === this.ed.fr.i); },
    edFrameCur() {
      const fs = (this.ed.fr || {}).frames || [];
      return fs[Math.max(0, Math.min(fs.length - 1, Number(this.ed.fr.i) || 0))] || null;
    },
    edCropBox() {
      const t = this.ed.task || {};
      const c = t.Cropping || {};
      const r = this.edSti.Resolution || {};
      const w = Number(r.Width) || 0, h = Number(r.Height) || 0;
      if (!w || !h) return null;
      const pc = (v, d) => Math.max(0, Math.min(49, 100 * (Number(v) || 0) / d));
      return { t: pc(c.Top, h), b: pc(c.Bottom, h), l: pc(c.Left, w), r: pc(c.Right, w), any: Boolean(c.Top || c.Bottom || c.Left || c.Right) };
    },
    edGeo() {
      const t = this.ed.task || {};
      return { Cropping: t.Cropping || {}, Width: t.Width, Height: t.Height, PixelAspectX: t.PixelAspectX, PixelAspectY: t.PixelAspectY,
               Padding: t.Padding || {}, Rotation: t.Rotation || 0, FlipVideo: Boolean(t.FlipVideo) };
    },
    edGeoSig() { return this.ed.open && this.ed.task ? JSON.stringify(this.edGeo) : ''; },
    // Skutečný převod v náhledu (2.20.0-dev.10): na čem záleží výsledný obraz; text pod náhledem – datový tok v místě a odhad celého filmu
    edTrySig() {
      if (!this.ed.open || !this.ed.task) return '';
      const { AudioTracks, SubtitleTracks, ChapterNames, IncludeChapterMarkers, StartPoint, EndPoint, PointToPointMode, MetaData, ...x } = this.ed.task;
      return JSON.stringify(x);
    },
    edTryText() {
      const fr = this.ed.fr, b = fr.big, v = Object.values(fr.tries.sig === this.edTrySig ? fr.tries.v : {}), mb = k => this.fmtN1(k / 1000);
      if (fr.tryErr) return fr.tryErr;
      if (!b || b.view !== 'enc' || b.i !== fr.i || !b.kbps) return this.t('ed_try_wait');
      const avg = v.reduce((a, k) => a + k, 0) / Math.max(1, v.length);
      return this.t('ed_try_note', mb(b.kbps), b.by || '?', this.secTxt(b.fps)) + (v.length > 1 ? ' ' + this.t('ed_try_avg', v.length, mb(avg)) : '');
    },
    edEncInfo() {
      const id = this.ed.task?.VideoEncoder?.ShortName || '';
      return (this.edOpts?.video || []).find(v => v.id === id) || null;
    },
    edEncLists() {
      const id = this.ed.task?.VideoEncoder?.ShortName || '';
      return this.edEnc[id] || { presets: [], tunes: [], profiles: [], levels: [] };
    },
    edIsCq() { return Number(this.ed.task?.VideoEncodeRateType ?? 2) === 2; },
    edQuality() { return (this.edEncInfo && this.edEncInfo.quality) || { name: 'RF', min: 0, max: 51, step: 1 }; },
    // kodér bez nastavení kvality (bezztrátové FFV1, ProRes podle profilu…) – posuvník RF 0–51 by byl nesmyslný
    edSrtCharsets() {
      return [{ v: 'UTF-8', l: 'UTF-8' }, { v: 'CP1250', l: this.t('ed_srt_cs_1250') }, { v: 'ISO-8859-2', l: 'ISO-8859-2' },
        { v: 'CP1252', l: this.t('ed_srt_cs_1252') }, { v: 'ISO-8859-1', l: 'ISO-8859-1' }, { v: 'CP1251', l: this.t('ed_srt_cs_1251') },
        { v: 'UTF-16', l: 'UTF-16' }];
    },
    edHasQuality() { return !this.edEncInfo || Boolean(this.edEncInfo.quality); },
    // posuvník kvality jako v HandBrake: doprava vyšší kvalita = nižší číslo RF / CQ (2.16.0-dev.15, GUI-2.1.5a)
    edRfSlider: {
      get() { const q = this.edQuality; return Number(q.min) + Number(q.max) - Number((this.ed.task || {}).Quality || 0); },
      set(v) { const q = this.edQuality; if (this.ed.task) this.ed.task.Quality = Math.round((Number(q.min) + Number(q.max) - Number(v)) * 100) / 100; }
    },
    // posuvník RF / CQ po 0,5 jako v HandBrake (kodéry s jemnějším krokem, x264 / x265 0,1); číslo se dá zapsat přesněji
    edRfSliderStep() { const s = Number(this.edQuality.step) || 1; return s < 0.5 ? 0.5 : s; },
    prepRfOptions() { const out = []; for (let q = 14; q <= 28; q += 0.5) out.push(q); return out; },
    edInterlaced() { return Boolean((this.edSti.HBC || {}).InterlaceDetected); },
    edAnamWarn() {
      const t = this.ed.task || {};
      const sh = Number((this.edSti.Resolution || {}).Height || 0);
      return Number(t.Anamorphic) === 4 && Number(t.MaxHeight || 0) > 0 && sh > Number(t.MaxHeight) &&
        Number(t.PixelAspectX || 1) !== Number(t.PixelAspectY || 1);
    },
    // Nastavení → Nové úlohy (2.16.0-dev.4)
    prepRules() { return (this.state.settings && this.state.settings.prep_track_rules) || { scope: 'hbc_user', langs: [], others: 'drop', commentary: 'keep', ac3: '448', ac3_scope: 'auto', ac3_dts: true, ac3_reuse: true, sub_order: true }; },
    prepAc3Scope() { return this.ac3ScopeOf(this.prepRules); },
    prepAc3Br() { return String(this.prepRules.ac3) === '640' ? '640' : '448'; },
    prepAc3Br2() { const v = String(this.prepRules.ac3_2ch || ''); return ['224', '256', '320', '384', '448'].includes(v) ? v : '320'; },
    // Zdroj úlohy má stopu LPCM / PCM (lišta Doplňky HB Clusteru ukáže LPCM 1:1 jen tehdy)
    edHasPcmSrc() { return (this.edSti.AudioTracks || []).some(s => this.edIsPcmSrc(s)); },
    prepNaming() { return (this.state.settings && this.state.settings.prep_naming) || { profile: 'off', template: '' }; },
    // Jazyky k výběru (2.16.0-dev.24): nejdřív jazyky prohlížeče a webu, pak podle abecedy, „nezjištěný jazyk“ poslední
    prepLangAll() {
      const nav = typeof navigator !== 'undefined' ? (navigator.languages || [navigator.language]) : [];
      const top = [...new Set([...nav, this.uiLang, 'en'].map(x => PREP_LANG_2[String(x || '').toLowerCase().split('-')[0]]).filter(Boolean))].slice(0, 4);
      const rest = PREP_LANG_CODES.filter(c => c !== 'und' && !top.includes(c)).sort((a, b) => this.prepLangFull(a).localeCompare(this.prepLangFull(b), this.uiLang));
      return { top, rest };
    },
    prepLangChoices() { return this.prepLangLeft(this.prepRules.langs); },
    // Jazyky zvuku a titulků v průvodci: první = jazyk uživatele, ostatní za ním; stopy bez uvedeného jazyka se drží na konci samy
    onbLangMine() { const l = this.prepRules.langs || []; return l.find(c => c !== 'und') || ''; },
    onbLangMore() { const m = this.onbLangMine; return (this.prepRules.langs || []).filter(c => c !== 'und' && c !== m); },
    // Presety, které mají vlastní jazyky nebo pořadí zvuku (okno presetu → Vlastní pravidla) – Nastavení na ně upozorní
    prepOwnLangPresets() { return (this.presets.items || []).filter(p => p.own_langs); },
    ppxShareOwn() { return this.prepOwnLangPresets.filter(p => p.key !== this.ppx.key).map(p => p.name); },
    ppLangsText() { return this.t('pp_langs_now', (this.prepRules.langs || []).map(c => this.prepLangFull(c)).join(', ') || this.t('langs_all_short')); },
    // Nápověda pod „?“ (2.20.0-dev.2): jen to, co se u téhle úlohy opravdu ukazuje
    edAudioHelp() {
      const t = (k) => this.t(k); const out = []; const tr = (this.ed.task && this.ed.task.AudioTracks) || [];
      const st = tr.map((a, i) => this.edDtsState(i)).filter(Boolean);
      if (st.includes('in')) out.push([t('ed_dts_in'), t('ed_dts_in_tip')]);
      if (st.length) out.push([t('ed_dts_split_btn') + ' / ' + t('ed_dts_merge_btn'), t('ed_dts_split_help')]);
      if (tr.some((a, i) => !this.edDtsState(i) && !this.edDtsPairOf(i) && this.edAudioCoreOf(a))) out.push([t('ed_dts_core_short'), t('ed_aud_core_tip')]);
      if (tr.some((a, i) => this.edNeedsAc3(a, i))) out.push(['+ ' + t('ed_addon_ac3'), t('ed_add_ac3_tip')]);
      if (tr.some(a => this.edTrackRole(a) === 'ac3')) out.push([t('ed_role_ac3'), t('ed_role_ac3_tip')]);
      if (tr.some(a => this.edTrackSound(a) === 'commentary')) out.push([t('prep_commentary'), t('prep_rl_tip_commentary')]);
      if (tr.some(a => this.edTrackSound(a) === 'ad')) out.push([t('prep_rl_ad'), t('prep_rl_tip_ad')]);
      return out;
    },
    edFootHelp() {
      const t = (k) => this.t(k); const e = this.ed; const out = [];
      if (e.mode !== 'draft') return out;
      const fresh = !(e.queued && e.queued.length);
      if (fresh && this.edIsTitleVariant) out.push([t('ed_discard_btn'), t('ed_reset_title_tip')], [t('ed_remove_title_btn'), t('ed_remove_title_tip')]);
      else if (fresh && this.edIsSpare) out.push([t('prep_remove_job_btn'), t('ed_remove_job_tip')]);
      else if (fresh && this.edIsVariant) out.push([t('ed_discard_variant_btn'), t('ed_discard_variant_tip')]);
      else if (fresh) out.push([t('ed_discard_btn'), t('ed_discard_tip')]);
      out.push([t('ed_queue_next_btn'), t('ed_queue_next_tip')]);
      return out;
    },
    edIsVariant() { return Boolean(this.ed.m && this.ed.m.variant && this.ed.m.variant !== 'main'); },
    // titul disku (další verze filmu, bonus, díl) – Odebrat ho odškrtne trvale, Vrátit výchozí je zvlášť (R7)
    edIsTitleVariant() { return Boolean(this.ed.m && ['cut', 'extra', 'episode'].includes(this.ed.m.variant)); },
    // otevřená je nová úloha z Převést znovu, která ještě nebyla ve frontě (2.18.0-dev.3)
    edIsAgain() { return Boolean(this.ed.mode === 'draft' && this.ed.id && this.ed.id === this.ed.againId); },
    // hlavní úloha filmu, který má ještě jinou (další varianta, ve frontě, převedená): Odebrat ji opravdu odebere, znovu
    // se nezaloží – tlačítko se proto nejmenuje Vrátit výchozí (2.17.0-dev.13)
    edIsSpare() {
      if (!this.ed.m || this.ed.mode !== 'draft' || this.edIsVariant) return false;
      const r = (this.prep.items || []).find(x => (x.jobs || []).some(j => j.draft === this.ed.id));
      if (!r) return false;
      const st = r.state || {};
      return Boolean((st.queued_ids || []).length || st.done_job || (st.counts && st.counts.done)
        || (r.jobs || []).some(j => j.draft !== this.ed.id && (j.variant || 'main') === 'main'));
    },
    edChecksErr() { return (this.ed.checks || []).filter(c => c.level === 'error'); },
    edChecksOther() { return (this.ed.checks || []).filter(c => c.level !== 'error'); },
    edPresetGroups() {
      // výběr presetu: HB Cluster, vlastní (podle složek), vestavěné HandBrake (podle složek)
      const order = [], by = {};
      const add = (label, p) => { if (!by[label]) { by[label] = []; order.push(label); } by[label].push(p); };
      for (const p of this.presets.items || []) if (p.kind === 'hbc') add(p.set === 'av1' ? 'HB Cluster AV1' : 'HB Cluster', p);
      for (const p of this.presets.items || []) if (p.kind === 'user') add(this.t('pp_group_user', p.folder), p);
      for (const p of this.presets.items || []) if (p.kind === 'hb') add(this.t('pp_group_hb', p.folder), p);
      return order.map(label => ({ label, items: by[label] }));
    },
    edSubSources() { return this.edSti.Subtitles || []; },
    edPresetSel: {
      get() { return this.ed.presetKey || ''; },
      set(v) { this.edSetPreset(v); }
    },
    ppDefaultSel: {
      get() { return this.presets.def || 'auto'; },
      set(v) { this.ppSetDefault(v); }
    },
    edTabs() {
      const n = this.ed.task || {};
      return [
        { id: 'summary', label: this.t('ed_tab_summary') },
        { id: 'dimensions', label: this.t('ed_tab_dimensions') },
        { id: 'filters', label: this.t('ed_tab_filters') },
        { id: 'video', label: this.t('ed_tab_video') },
        // počet stop ve výsledku – jádro DTS sloučené do DTS-HD MA se nepočítá (2.16.0-dev.17, jako číslo stopy)
        { id: 'audio', label: this.t('ed_tab_audio'), count: (n.AudioTracks || []).filter((_, i) => !this.edAudioHidden(i)).length },
        { id: 'subtitles', label: this.t('ed_tab_subtitles'), count: (n.SubtitleTracks || []).length },
        { id: 'chapters', label: this.t('ed_tab_chapters') },
        { id: 'cli', label: this.t('ed_tab_cli') }
      ];
    },
    edCanQueue() {
      // 2.16.0-dev.17 (N2): po Do fronty jde další varianta odeslat až po změně (do té doby by šla stejná úloha znovu)
      return this.ed.mode === 'draft' && Boolean(this.ed.m) && !this.ed.busy && !this.ed.saving && !this.edChecksErr.length
        && !this.ed.needFork;
    },
    edCanQueueCopy() {
      // Dokončené → Upravit jako novou (2.16.0-dev.7)
      return this.ed.mode === 'copy' && Boolean(this.ed.m) && !this.ed.busy && !this.ed.saving && !this.ed.lockLost
        && !this.edChecksErr.length;
    },
    ppGroups() {
      const out = [];
      for (const g of this.edPresetGroups) out.push(g);
      return out;
    },
    ppUserCount() { return (this.presets.items || []).filter(p => p.kind === 'user').length; },
    edPadModes() {
      const cur = Number((this.ed.task?.Padding || {}).Mode || 0);
      const out = [{ v: 0, label: this.t('ed_pad_none') }];
      if (cur >= 1 && cur <= 3) out.push({ v: cur, label: this.t('ed_pad_mode_' + cur), disabled: true });
      out.push({ v: 4, label: this.t('ed_pad_custom') });
      return out;
    },
    edResLimits() { return ED_RES_LIMITS; },
    edFpsList() { return ED_FPS; },
    edPassthruCodecs() {
      return (this.edOpts?.audio || []).filter(a => a.IsPassthru && !a.IsAutoPassthru).map(a => a.ShortName);
    },
    isMobileSettings() { return this.windowWidth < 768; },   // stejná hranice jako spodní lišta (md)
    mobileBottomItems() {
      // 2.16.0-dev.13 (autor 11. 12.): dole jako na počítači Příprava → Fronta → Dokončené, pak Workery; Monitoring v nabídce Více
      const all = this.navTabGroups.flat();
      return ['prep', 'queue', 'history', 'workers'].map(id => all.find(x => x.id === id)).filter(Boolean);
    },
    mobileMoreItems() {
      const all = this.navTabGroups.flat();
      return [{ id: 'search', label: this.t('mobile_search_lbl'), icon: 'search', badgeText: '', badgeCls: '' }]
        .concat(['monitoring', 'logs', 'settings'].map(id => all.find(x => x.id === id)).filter(Boolean));
    },
    isSearchPanelOpen() {
      // 2.16.0-dev.13: v Dokončených jako ve Frontě – pod ikonou lupy; s hledaným textem nebo filtrem zůstane otevřené
      if (this.activeTab === 'history') return this.historySearchOpen || this.historyFilterCount > 0;
      return this.activeTab === 'search' || this.queueFiltersExpanded;
    },
    historyFilterCount() { return ((this.searchQuery || '').trim() ? 1 : 0) + this.moreFiltersCount; },
    // plovoucí lišta výběru (2.16.0-dev.13): jedna pro Frontu, Hledání, Dokončené i Nové úlohy
    selDockTab() {
      if ((this.activeTab === 'queue' || this.activeTab === 'search') && this.selectedIds.length) return 'queue';
      if (this.activeTab === 'history' && this.selectedHistoryIds.length) return 'history';
      if (this.activeTab === 'prep' && (this.prepSelAny || this.prepTaskOn)) return 'prep';
      return '';
    },
    // Hromadná akce na pozadí (2.17.0-dev.4): stovky úloh trvají – lišta výběru ukáže, co se děje a kolik je hotovo
    prepTaskOn() { return Boolean(this.prepTask && this.prepTask.running && this.prepTaskShow); },
    prepTaskText() {
      const t = this.prepTask || {};
      const v = (this.prepTaskPending && this.prepTaskPending.value != null) ? this.prepTaskPending.value : t.value;
      if (t.kind === 'series') return v && v !== 'auto' ? this.t('prep_task_series', this.presetNameOf(v)) : this.t('prep_task_series_clear');
      if (t.kind === 'multi') return this.t('prep_task_multi');
      if (t.action === 'preset') return v ? this.t('prep_task_preset', this.presetNameOf(v)) : this.t('prep_task_preset_dflt');
      if (t.action === 'rf') return this.t('prep_task_rf', this.prepRfFmt(v));
      const k = 'prep_task_' + (t.action || '');
      return this.t(k) !== k ? this.t(k) : this.t('prep_task_any');
    },
    prepTaskCount() {
      const t = this.prepTask || {};
      return t.total ? this.t('prep_task_n', Math.min(t.done || 0, t.total), t.total) : '';
    },
    prepTaskPct() {
      const t = this.prepTask || {};
      return t.total ? Math.max(2, Math.min(100, Math.round(100 * (t.done || 0) / t.total))) : 0;
    },
    // hodnoty v liště výběru: během akce už zvolený preset / RF (dřív dlouho „různé“, i když se nastavovaly)
    prepSelShown() {
      const v = { ...this.prepSelVals }, p = this.prepTaskPending;
      if (p && p.action === 'preset' && p.value) v.preset = p.value;
      if (p && p.action === 'rf' && p.value != null && p.value !== '') v.rf = String(Number(p.value));
      return v;
    },
    // Co dělají tlačítka lišty výběru – jedno „?“ (2.20.0-dev.2); v detailu filmu totéž plus jeho vlastní tlačítka
    prepBulkHelp() {
      const t = (k) => this.t(k);
      return [[t('prep_bulk_preset'), t('prep_bulk_preset_tip')], [t('prep_bulk_rules'), t('prep_bulk_rules_tip')], [t('prep_bulk_1080p'), t('prep_bulk_1080p_tip')],
              [t('prep_bulk_rename'), t('prep_bulk_rename_tip')], [t('prep_bulk_size'), t('prep_bulk_size_tip')], [t('prep_act_queue'), t('prep_bulk_queue_tip')]];
    },
    prepDetailHelp() {
      const s = this.prepDetail.src;
      if (!s || s.status !== 'ready') return [];
      if (!(s.jobs || []).length) return ['done', 'queued'].includes((s.state || {}).k) ? [[this.t('prep_act_again'), this.t('prep_act_again_tip')]] : [];
      const n = this.prepDetailEditable(s).length;
      return this.prepBulkHelp.slice(0, 4).concat(n > 1 ? [[this.t('prep_act_edit_all', n), this.t('prep_act_edit_all_tip')]] : []);
    },
    prepSelHidden() {
      // vybrané zdroje, které filtr STAV nebo hledání schovává (P18) – lišta je ukáže („+ 2 skryté“), jdou zrušit
      if (this.activeTab !== 'prep') return [];
      const vis = new Set(this.prepViewIds);
      return this.prepSel.filter(i => !vis.has(i));
    },
    selDockCountText() {
      if (this.selDockTab === 'queue') return this.t('bulk_selected_lbl') + ' ' + this.selectedIds.length;
      if (this.selDockTab === 'history') return this.t('bulk_selected_lbl') + ' ' + this.selectedHistoryIds.length;
      if (this.selDockTab === 'prep') return (this.prepSel.length ? this.t('prep_sel_count', this.prepSel.length) + ' · ' : '') + this.t('prep_sel_jobs_n', this.prepSelJobIds.length);
      return '';
    },
    prepSearchShown() { return this.prepSearchOpen || !!(this.prepQ || '').trim(); },
    // Globální hledání 🔍 (2.16.0-dev.13): i zdroje v Přípravě – stejná slova jako v hledání Přípravy (název, rok, soubor,
    // výstup úlohy, bez diakritiky); bez hledaného textu nic (seznam Přípravy má vlastní záložku)
    searchPrepItems() {
      if (this.activeTab !== 'search' || !this.searchInPrep) return [];
      const q = this.prepNorm(this.searchQuery);
      const w = q ? q.split(/\s+/).filter(Boolean) : [];
      if (!w.length) return [];
      return (this.prep.items || []).filter(r => { const h = this.prepHay(r); return w.every(x => h.includes(x)); });
    },
    logsSearchShown() { return this.logsSearchOpen || !!(this.logsSearchQuery || '').trim(); },
    prepSortLabel() {
      const o = this.prepSortOpts.find(x => x.k === this.prepSortKey);
      return (o ? o.label : this.prepSortKey) + ' ' + (this.prepSortDir === 'asc' ? '↑' : '↓');
    },
    searchableJobsPool() {
      const out = [];
      if (this.searchInQueue) {
        for (const j of (this.state.queue || [])) {
          out.push(j);
        }
      }
      if (this.searchInCompleted) {
        for (const h of (this.historyList || [])) {
          out.push(h);
        }
      }
      return out;
    },
    unifiedFilterStats() {
      const resRank = { '4K → 4K': 1, '1080p → 1080p': 2, '4K → 1080p': 3, '720p → 720p': 4, '576p → 576p': 5 };
      const resMap = {};
      const presetSet = new Set();
      const workerSet = new Set();
      const verSet = new Set();
      let premuxOk = 0;
      let premuxFb = 0;
      let netFallback = 0;
      let ineffective = 0;
      const encMap = {};

      for (const j of this.searchableJobsPool) {
        const encDev = this.jobEncDevice(j);
        if (encDev) encMap[encDev] = (encMap[encDev] || 0) + 1;
        if (j.res_in && j.res_out) {
          const rk = `${j.res_in} → ${j.res_out}`;
          resMap[rk] = (resMap[rk] || 0) + 1;
        }
        if (j.premux_status === 'OK' || j.premux_applied) premuxOk++;
        else if (j.premux_status === 'FALLBACK' || (j.is_disc_source && !j.premux_applied)) premuxFb++;
        if (j.is_net_fallback) netFallback++;
        if (j.is_ineffective) ineffective++;
        if (j.preset_name) presetSet.add(j.preset_name);
        if (j.worker_name) workerSet.add(j.worker_name);
      }
      if (this.searchInCompleted) {
        for (const h of (this.historyList || [])) {
          const v = this.extractJobWorkerVersion(h);
          if (v) verSet.add(v);
        }
      }
      const resList = Object.entries(resMap)
        .map(([label, count]) => ({ label, count }))
        .sort((a, b) => ((resRank[a.label] || 99) - (resRank[b.label] || 99)) || a.label.localeCompare(b.label));
      const versions = Array.from(verSet).sort().reverse();
      // Filtr „Na čem“: CPU, pak souhrn všech grafik (jen když jsou ve frontě aspoň dvě různé), pak jednotliví výrobci
      const gpuDevs = HB_GPU_DEVICES.filter(d => encMap[d] > 0);
      if (gpuDevs.length >= 2) encMap.gpu = gpuDevs.reduce((sum, d) => sum + encMap[d], 0);
      const encList = HB_ENC_DEVICE_ORDER.filter(d => encMap[d] > 0).map(d => ({ key: d, label: this.encDevLabel(d), count: encMap[d] }));

      return {
        resList,
        resMap,
        encList,
        encMap,
        premuxOk,
        premuxFb,
        netFallback,
        ineffective,
        presets: Array.from(presetSet).sort((a, b) => a.localeCompare(b)),
        workers: Array.from(workerSet).sort((a, b) => a.localeCompare(b)),
        versions
      };
    },
    // Živé logy: jedna časová osa z Manageru i všech workerů. Řádky mají tvar "[YYYY-MM-DD HH:MM:SS] [ZDROJ] zpráva".
    allLogEntries() {
      const p = this.logParser();
      const seen = this.logsRange === 'live' ? null : this.histLogRaw;
      const src = (list, fb) => (list || []).filter(l => !seen || !seen.has(l)).map(l => p(l, fb));
      const live = src(this.logsData?.manager_logs, 'MANAGER').concat(src(this.logsData?.worker_logs, 'W'));
      // živá paměť sahá u tichého workeru dál než zvolené období – starší řádky nepřidávat
      return this.sortLogEntries(seen ? this.histLogEntries.concat(live.filter(e => !e.ep || e.ep >= this.logsHist.from)) : live);
    },
    // Starší řádky ze souborů Manageru (Období, 2.17.0-dev.14) – rozebrané jednou, živé řádky se k nim jen přidávají
    histLogEntries() {
      const p = this.logParser(), h = this.logsHist;
      return h.mgr.map(l => p(l, 'MANAGER')).concat(h.wrk.map(l => p(l, 'W')));
    },
    histLogRaw() { return new Set(this.logsHist.mgr.concat(this.logsHist.wrk)); },
    logsRanges() { return ['live', '1', '7', '30'].map(k => ({ k, label: this.t('logs_range_' + k) })); },
    logsCountText() {
      const n = this.filteredLogEntries.length;
      const first = this.filteredLogEntries.find(e => e.ep);
      const num = n.toLocaleString(this.uiLang === 'cs' ? 'cs-CZ' : 'en-US');
      return first ? this.t('logs_count_since', num, this.formatDateTime(first.ep)) : this.t('logs_count', num);
    },
    // Posuny času Manageru a workerů pro Živé logy jako text: computed allLogEntries se přepočítá jen při změně (Vue 3.4+
    // nespouští závislé computed, když se hodnota nezměnila) – S10 (2.16.0-dev.16, AUD-5.5c)
    logTzKey() {
      const offOf = (v) => (v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v)) ? Number(v) : null);
      const w = [];
      for (const x of (this.state?.workers || [])) {
        const o = offOf(x?.telemetry?.diag?.tz_off);
        w.push([x.worker_name, o !== null ? o : (x.is_windows === false ? 0 : null)]);
      }
      return JSON.stringify({ m: offOf(this.state?.tz_offset_min), w });
    },
    // Shrnutí nástrojů a úložiště pro sbalený řádek v Monitoringu
    monToolsSummary() {
      if (this.toolsetDownloading) return { level: 'build', cls: 'bg-sky-950 border-sky-600 text-sky-200', text: this.t('mon_tools_downloading') };
      if (this.missingBinariesCount > 0) return { level: 'err', cls: 'bg-rose-950 border-rose-600 text-rose-200', text: this.t('mon_tools_missing', this.missingBinariesCount) };
      if (this.anyToolNeedsUpdate) return { level: 'upd', cls: 'bg-violet-950 border-violet-500 text-violet-200', text: this.t('mon_tools_update') };
      return { level: 'ok', cls: 'bg-emerald-950 border-emerald-700 text-emerald-300', text: this.t('mon_tools_ok') };
    },
    monStorageOk() {
      // Úložiště Manageru v pořádku: Inputs i Outputs připojené a Outputs bez nedostatku místa (P28)
      const m = this.state?.storage_mounts;
      return Boolean(m) && Boolean(m.inputs_ok) && m.outputs_ok !== false && !this.state.output_storage?.is_low_space;
    },
    monToolsOpen() {
      if (this.monToolsUserToggled !== null) return this.monToolsUserToggled;
      const storageBad = Boolean(this.state?.storage_mounts) && !this.monStorageOk;
      return this.monToolsSummary.level === 'err' || storageBad;
    },
    secNetExpanded() {
      if (this.secNetUserToggled !== null) return this.secNetUserToggled;
      return Boolean(this.secInfo?.proxy_hint);
    },
    // Ruční přesouvání ve Frontě (2.16.0-dev.15, P2): i s filtrem „Čeká“ (právě čekající úlohy chce člověk řadit);
    // s hledáním a dalšími filtry, když je vidět souvislý úsek fronty. Manager přesune jen poslané úlohy mezi jejich
    // místa (/api/v2/jobs/reorder), skryté úlohy zůstanou, kde jsou.
    // Síť a přístup (Nastavení → Zabezpečení) má vlastní Uložit: rozepsané změny hlídat (2.16.0-dev.15, P27)
    settingsBar() { return this.activeTab === 'settings' && (this.settingsDirty || (this.secNetDirty && this.state.settingsSection === 'security')); },
    secNetDirty() {
      // proti hodnotám, které se do formuláře naposledy načetly (před prvním otevřením sekce nic rozepsaného není)
      if (!this.stateLoaded || !this.secNetBase) return false;
      return this._secNetNorm(this.secNet || {}) !== this.secNetBase;
    },
    dragBlockReason() {
      if (this.sqOn) return 'smart';
      if (this.activeTab !== 'queue') return 'tab';
      if (!['ALL', 'WAITING'].includes(this.filterStatus)) return 'status';
      if (!this.hasPanelFilterCriteria) return '';
      const all = (this.state.queue || []).filter(j => !RUNNING_STATES.includes(j.status) && j.status !== 'WAITING_DISK'
        && (this.filterStatus !== 'WAITING' || j.status === 'WAITING'));
      const vis = new Set(this.otherJobs.map(j => j.id));
      if (vis.size < 2) return 'few';
      const pos = all.map((j, i) => (vis.has(j.id) ? i : -1)).filter(i => i >= 0);
      return pos.length && pos[pos.length - 1] - pos[0] + 1 === pos.length ? '' : 'gaps';
    },
    canDragReorder() {
      return this.dragBlockReason === '';
    },
    // Pořadí workerů v Monitoringu i na záložce Workery: pracující -> volné -> offline, pak podle jména
    sortedWorkersForDisplay() {
      const rank = (w) => (!w.is_online ? 2 : ((w.active_jobs_count || 0) > 0 ? 0 : 1));
      return (this.state?.workers || []).slice().sort((a, b) => rank(a) - rank(b) || String(a.worker_name).localeCompare(String(b.worker_name)));
    },
    logSourceNames() {
      const names = new Set((this.state?.workers || []).map(w => w.worker_name));
      (this.logsData?.workers_with_logs || []).forEach(n => names.add(n));
      return ['MANAGER'].concat(Array.from(names).filter(n => n && n !== 'MANAGER').sort());
    },
    logsFilterSig() { return [this.logSources.join(), this.logsSearchQuery, this.logsOnlyErrors, this.logsHideProgress, this.logsRange].join('|'); },
    logsSrcNames() { return (this.logSources || []).map(s => (s === 'MANAGER' ? 'HB Manager' : s)).join(', '); },
    logsClearLabel() { return this.logSources.length ? this.t('logs_clear_sel_btn', this.logsSrcNames) : this.t('logs_clear_all_btn'); },
    logsClearConfirm() { return this.logSources.length ? this.t('logs_clear_sel_confirm', this.logsSrcNames) : this.t('logs_clear_confirm'); },
    visibleLogEntries() { const a = this.filteredLogEntries; return a.length > this.logsShown ? a.slice(-this.logsShown) : a; },
    filteredLogEntries() {
      const on = new Set(this.logSources || []);
      const q = (this.logsSearchQuery || '').toLowerCase().trim();
      return this.allLogEntries.filter(e => {
        if (on.size > 0 && !on.has(e.src)) return false;
        if (this.logsOnlyErrors && e.lvl === 'info') return false;
        if (this.logsHideProgress && e.pr) return false;
        if (q && !e.raw.toLowerCase().includes(q)) return false;
        return true;
      });
    },
    monitoringKpis() {
      const cs = this.clusterStats;
      const an = this.state.analytics || {};
      return [
        {
          k: 'eta', title: this.t('mon_queue_title'), color: 'text-slate-100',
          main: this.queueFinish.main, sub: this.queueFinish.sub
        },
        {
          k: 'fps', title: this.t('mon_speed_title'), color: 'text-slate-100',
          main: this.clusterSpeed.fps.toFixed(1) + ' fps', sub: this.t('mon_speed_sub', this.clusterSpeed.n, this.clusterSpeed.workers)
        },
        {
          k: 'cpu', title: this.t('mon_cpu_title'),
          color: 'text-slate-100',
          main: cs.weightedCpu.toFixed(1) + '\u00a0%',
          sub: `HandBrake:\u00a0<strong class="text-slate-200">${cs.weightedHbCpu.toFixed(1)}\u00a0%</strong> <span class="whitespace-nowrap">(${cs.totalCores} ${this.t('mon_threads_lbl')})</span>`
            + this.clusterGpus.map(g => `<br>${g.label}: <strong class="text-slate-200">${g.val}</strong>`).join('')
        },
        {
          k: 'ram', title: this.t('mon_ram_title'),
          color: 'text-slate-100',
          main: `${cs.ramUsed.toFixed(1)} / ${cs.ramTotal.toFixed(1)} GB`,
          sub: `HandBrake RAM: <strong class="text-slate-200">${cs.ramHb.toFixed(2)} GB</strong>`
        },
        {
          k: 'saved', title: this.t('mon_saved_title'),
          color: 'text-slate-100',
          main: this.formatBytes(an.total_saved_bytes || 0),
          sub: `${this.formatBytes(an.total_src_bytes || 0)} → ${this.formatBytes(an.total_out_bytes || 0)} (<strong class="text-emerald-300">-${this.totalSavedPct}%</strong>)`
        },
        {
          k: 'done', title: this.t('mon_count_title'),
          color: 'text-slate-100',
          main: String(an.completed_count || 0),
          sub: `${this.t('mon_encoding_time')} <strong class="text-slate-200">${this.formatSecondsHM(an.total_encoding_sec || 0)}</strong>`
            + ((this.state.eta_accuracy?.n >= 3 && this.state.eta_accuracy?.median_err_pct != null)
              ? `<br><span class="text-slate-400">${this.t('mon_eta_acc', Math.round(this.state.eta_accuracy.median_err_pct), this.state.eta_accuracy.n)}</span>` : '')
        }
      ];
    },
    themeNow() { return this.themeOwn || this.uiTheme; },
    onlineWorkers() { return (this.state.workers || []).filter(w => w.is_online); },
    linuxWorkersList() { return (this.state.workers || []).filter(w => String(w?.telemetry?.diag?.os || '').toLowerCase().includes('linux')); },
    // Sada nástrojů (2.15): Manager stahuje / ověřuje / instaluje archiv platformy (kontrola GitHubu se nepočítá)
    toolsetDownloading() { const ts = this.state.toolset || {}; return Boolean(ts.busy && ['download', 'verify', 'install'].includes(ts.phase)); },
    toolsetProgressPct() {
      const ts = this.state.toolset || {};
      if (ts.phase !== 'download') return ts.busy ? 100 : 0;
      return ts.total > 0 ? Math.min(100, Math.round((Number(ts.done || 0) / Number(ts.total)) * 100)) : 0;
    },
    missingBinariesCount() { return (this.state.toolset?.missing_binaries || []).length; },
    enabledWorkersCount() { return (this.state.workers || []).filter(w => w.is_enabled).length; },
    localTempWorkersCount() { return (this.state.workers || []).filter(w => w.use_local_temp).length; },
    prio4kWorkersCount() { return (this.state.workers || []).filter(w => w.prioritize_4k).length; },
    // Servisní úlohy (2.16.0-dev.6): společná volba všech workerů, nebo '' (každý jinak)
    allWorkersSvcHelp() {
      const l = this.state.workers || [];
      if (!l.length) return 'busy';
      const v = l[0].svc_help || 'busy';
      return l.every(w => (w.svc_help || 'busy') === v) ? v : '';
    },
    allWorkersEnabled() { const l = this.state.workers || []; return l.length > 0 && this.enabledWorkersCount === l.length; },
    allWorkersLocalTemp() { const l = this.state.workers || []; return l.length > 0 && this.localTempWorkersCount === l.length; },
    allWorkersPrio4k() { const l = this.state.workers || []; return l.length > 0 && this.prio4kWorkersCount === l.length; },
    // Zpracování videa: 'recommended' (výchozí úklidy navíc) / 'handbrake' (výstup přesně jako desktopový HandBrake) / 'custom'
    videoProfile() {
      const s = this.state.settings || {};
      // odstranění prokládání se nastavuje v Nastavení → Příprava: profil ho při volbě nastaví, ale jeho přepnutí
      // v Přípravě profil na „Vlastní“ nemění (2.16.0-dev.15, GUI-3.3.1 – přepínače v této sekci se nezměnily)
      const same = (p) => Object.keys(p).filter(k => k !== 'prep_interlace_auto')
        .every(k => (k === 'burn_in_subs' ? (s[k] || 'respect') : k === 'dts_hd_mode' ? (s[k] || 'keep_both') : k === 'ineffective_action' ? (s[k] || 'none') : Boolean(s[k])) === p[k]);
      if (same(this.videoProfileValues('handbrake')) && !s.smart_premux) return 'handbrake';
      if (same(this.videoProfileValues('recommended'))) return 'recommended';
      return 'custom';
    },
    anyWorkerCanPremux() { const l = this.state.workers || []; return l.length > 0 && l.some(w => this.isWorkerPremuxReady(w)); },
    isClusterIntakeActive() {
      if (this.state.maintenance_mode) return false;
      const l = this.state.workers || [];
      return l.length === 0 || this.enabledWorkersCount > 0;
    },
    outdatedWorkersCount() {
      const t = this.state.worker_target_version;
      if (!t) return 0;
      return (this.state.workers || []).filter(w => w.is_online && w.version && w.version !== '?' && w.version !== t).length;
    },
    managerEngineBadge() {
      const me = this.state.storage_mounts?.manager_engine;
      // 2.16.0-dev.15 (P29): texty z překladů (dřív anglicky napevno i v češtině)
      if (!me) return { cls: 'bg-slate-800 border-slate-700 text-slate-300', text: this.t('mon_engine_loading'), tooltip: '' };
      const allCentral = me.hbcli_central && me.ffprobe_central && me.sevenzip_central;
      const tip = [
        this.t('mon_engine_tip_head'),
        this.t('mon_engine_tip_hb', me.hbcli_version || '?'),
        this.t('mon_engine_tip_ffprobe', me.ffprobe_version || '?'),
        this.t('mon_engine_tip_7z', me.sevenzip_version || '?')
      ].join('\n');
      if (me.all_ok && allCentral) return { cls: 'bg-emerald-950 border-emerald-700 text-emerald-300', text: this.t('mon_engine_ok'), tooltip: tip };
      if (me.all_ok) return { cls: 'bg-slate-800 border-slate-600 text-slate-200', text: this.t('mon_engine_fallback'), tooltip: tip };
      return { cls: 'bg-rose-950 border-rose-600 text-rose-200 hb-sync-pulse', text: this.t('mon_engine_missing'), tooltip: tip };
    },
    headerBubbleUniformWidthPx() {
      const cpuSrc = this.workerCpuSourcePref();
      const ramSrc = this.workerRamSourcePref();
      const ramFmt = this.ramFormatPref();
      const cpuChars = cpuSrc === 'hb' ? 12 : (cpuSrc === 'system' ? 9 : 19);
      const sysRamChars = (ramFmt === 'gb_pct' || ramFmt === 'pct_gb') ? 21 : (ramFmt === 'pct_only' ? 4 : 14);
      const ramChars = ramSrc === 'hb' ? 16 : (ramSrc === 'system' ? (5 + sysRamChars) : (5 + sysRamChars + 14));
      const telemWidthPx = Math.ceil(Math.max(cpuChars, ramChars) * 5.65 + 24);
      // Tečka + jméno + pevná rezerva na ikony stavu (BUBBLE_ICON_RESERVE_PX). Stav šířku nemění: ikony, které se do
      // rezervy nevejdou, zkrátí jméno (celé je v tooltipu), bublina zůstane stejně široká.
      let maxTopRowPx = 148;
      for (const w of (this.onlineWorkers || [])) {
        const nameLen = String(w?.worker_name || '').length;
        const topPx = 28 + Math.ceil(nameLen * 6.8) + BUBBLE_ICON_RESERVE_PX;
        if (topPx > maxTopRowPx) maxTopRowPx = topPx;
      }
      // Odhad podle počtu znaků nesedí na každé písmo (Windows × Linux) – po vykreslení se jméno změří
      // (measureBubbleContent) a bublina se rozšíří, aby se nemuselo zkracovat
      const bc = this.bubbleContent;
      const measuredPx = (bc.px && bc.sig === this.workersNameSignature()) ? bc.px : 0;
      return Math.max(telemWidthPx, maxTopRowPx, measuredPx);
    },
    effectiveWorkersView() {
      if (this.workersPlacementMode === 'hidden') return 'hidden';
      if (this.workersPlacementMode === 'compact' || this.windowWidth < 1024) return 'compact';
      // 2.16.0-dev.8: panel jen do volného okraje vedle obsahu (1640 px + 2 × (16 rem + 20 px) ≈ 2 240 px) – obsah se nezúží.
      // S širší stránkou volný okraj není a obsah panelu uhne (sideIn, 2.20.0-dev.20); na tabulky mu zbyde aspoň 1 280 px.
      const sideFits = this.windowWidth >= (this.pageWidth === 'normal' ? 2240 : 1600);
      if (this.workersPlacementMode === 'sidebar') return sideFits ? 'sidebar' : 'compact';
      if (this.headerOverflowing) {
        return sideFits ? 'sidebar' : 'compact';
      }
      return 'bubbles';
    },
    sideIn() { return this.pageWidth !== 'normal' && this.effectiveWorkersView === 'sidebar'; },
    // obsah stránky aspoň 1 900 px: karty ve Frontě mají štítky vedle názvu, workery jsou ve dvou sloupcích
    pageXl() { return Math.min({ normal: 1600, wide: 2000, full: 1e9 }[this.pageWidth], this.windowWidth - 40 - (this.sideIn ? 276 : 0)) >= 1900; },
    totalQueueCount() { return (this.state.queue || []).length; },
    totalActiveCount() { return (this.state.queue || []).filter(j => RUNNING_STATES.includes(j.status)).length; },
    totalFrozenActiveCount() { return (this.state.queue || []).filter(j => RUNNING_STATES.includes(j.status) && j.is_paused).length; },
    allActiveFrozen() { return this.totalActiveCount > 0 && this.totalFrozenActiveCount === this.totalActiveCount; },
    // Pozastavené (zmrazené) běžící převody podle workeru – ikona pauzy v bublině, oranžová barva, když stojí všechny
    frozenJobsByWorker() {
      const m = {};
      for (const j of (this.state.queue || [])) {
        if (j.is_paused && j.worker_name && RUNNING_STATES.includes(j.status)) m[j.worker_name] = (m[j.worker_name] || 0) + 1;
      }
      return m;
    },
    totalWaitingCount() { return (this.state.queue || []).filter(j => j.status === 'WAITING').length; },
    // Hotové filmy čekající na místo na disku. Film odhlášeného workeru (vypnutý počítač, zastavený kontejner) čeká
    // na svůj worker, ne na disk – do upozornění na plný disk se nepočítá (2.16.0-dev.31, Velká zkouška 18. 12.)
    totalWaitingDiskCount() { return (this.state.queue || []).filter(j => j.status === 'WAITING_DISK' && !j.held_for_worker).length; },
    // Všechny podržené hotové filmy (i ty, které čekají na worker) – počet zbývajících úloh
    totalWaitingDiskAll() { return (this.state.queue || []).filter(j => j.status === 'WAITING_DISK').length; },
    totalPausedCount() { return (this.state.queue || []).filter(j => j.status === 'PAUSED').length; },
    errorCount() { return (this.state.queue || []).filter(j => j.status === 'ERROR').length; },
    hasPanelFilterCriteria() {
      return Boolean(
        (this.searchQuery || '').trim() ||
        this.filterPreset ||
        this.filterRes ||
        this.filterWorker ||
        this.filterVersion ||
        this.filterPremux ||
        this.filterEncDev ||
        this.filterNetFallback ||
        this.filterIneffective
      );
    },
    queuePanelFilterCount() {
      let n = 0;
      if ((this.searchQuery || '').trim()) n++;
      if (this.filterPreset) n++;
      if (this.filterRes) n++;
      if (this.filterWorker) n++;
      if (this.filterVersion) n++;
      if (this.filterPremux) n++;
      if (this.filterEncDev) n++;
      if (this.filterNetFallback) n++;
      if (this.filterIneffective) n++;
      if (this.searchInCompleted) n++;
      return n;
    },
    hasUnseenChangelog() {
      const v = this.state?.manager_version || '';
      return Boolean(v) && this.changelogSeenVersion !== v;
    },
    hasActiveFilters() { return Boolean(this.filterStatus !== 'ALL' || this.hasPanelFilterCriteria); },
    // Pruh aktivních filtrů – vidět i při sbaleném panelu, každý filtr jde zrušit křížkem
    activeFilterChips() {
      const out = [];
      if (this.activeTab === 'queue' && this.filterStatus !== 'ALL') {
        const stKey = { ACTIVE: 'running_lbl', WAITING: 'waiting_lbl', WAITING_DISK: 'waiting_disk_lbl', PAUSED: 'paused_lbl', ERROR: 'errors_lbl' }[this.filterStatus];
        out.push({ key: 'status', label: stKey ? this.t(stKey) : this.filterStatus });
      }
      const q = (this.searchQuery || '').trim();
      if (q) out.push({ key: 'search', label: '„' + q + '“' });
      if (this.filterPreset) out.push({ key: 'preset', label: this.filterPreset });
      if (this.filterWorker) out.push({ key: 'worker', label: 'Worker: ' + this.filterWorker });
      if (this.filterVersion) out.push({ key: 'version', label: 'v' + this.filterVersion });
      if (this.filterRes) out.push({ key: 'res', label: this.filterRes });
      if (this.filterEncDev) out.push({ key: 'enc', label: this.encDevLabel(this.filterEncDev) });
      if (this.filterPremux) out.push({ key: 'premux', label: this.filterPremux === 'OK' ? this.t('premux_ok') : this.t('filter_premux_fb') });
      if (this.filterNetFallback) out.push({ key: 'net', label: this.t('filter_temp_save') });
      if (this.filterIneffective) out.push({ key: 'ineffective', label: this.t('hist_higher_br') });
      return out;
    },
    filterShownInfo() {
      const qAll = (this.state.queue || []).length;
      if (this.activeTab === 'history') return { shown: this.sortedHistory.length, total: this.historyLoading ? this.historyTotal : this.historyList.length };
      if (this.activeTab === 'search') return { shown: this.filteredQueue.length + this.sortedHistory.length + this.searchPrepItems.length, total: qAll + this.historyList.length + (this.searchInPrep ? (this.prep.items || []).length : 0) };
      return { shown: this.filteredQueue.length, total: qAll };
    },
    moreFiltersCount() {
      let n = 0;
      ['filterPreset', 'filterWorker', 'filterVersion', 'filterRes', 'filterPremux', 'filterEncDev', 'filterNetFallback', 'filterIneffective'].forEach(k => { if (this[k]) n++; });
      return n;
    },
    filteredQueue() {
      return (this.state.queue || []).filter(j => {
        if (this.activeTab === 'queue') {
          if (this.filterStatus === 'ACTIVE' && !RUNNING_STATES.includes(j.status)) return false;
          if (this.filterStatus !== 'ALL' && this.filterStatus !== 'ACTIVE' && j.status !== this.filterStatus) return false;
          if (this.filterStatus === 'WAITING_DISK' && j.held_for_worker) return false;     // čeká na worker, ne na disk
        }
        return this.matchesJobUnifiedFilters(j);
      });
    },
    activeJobs() { return this.filteredQueue.filter(j => RUNNING_STATES.includes(j.status) || j.status === 'WAITING_DISK'); },
    otherJobs() {
      const v = this.filteredQueue.filter(j => !RUNNING_STATES.includes(j.status) && j.status !== 'WAITING_DISK');
      if (!this.sqOn) return v;
      const at = (j) => (j.status !== 'WAITING' ? 3e12 : (j.pl ? j.pl.s : 2e12));       // s chytrou frontou podle plánu (2.19.0-dev.3)
      // začínají zároveň: napřed Hned teď a Jako další, potom dřív hotové
      return v.map((j, i) => [at(j), -(j.run_when || 0), j.pl ? j.pl.e : 0, i, j]).sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2] || a[3] - b[3]).map(x => x[4]);
    },
    searchQueueRunningCount() { return this.filteredQueue.filter(j => RUNNING_STATES.includes(j.status)).length; },
    searchQueueWaitingCount() { return this.filteredQueue.filter(j => j.status === 'WAITING').length; },
    totalPages() {
      if (!this.enablePagination || this.perPage >= 10000) return 1;
      return Math.max(1, Math.ceil(this.otherJobs.length / this.perPage));
    },
    // Příprava: které filmy a série jsou na stránce, z rozbalené série kolik dílů (max) a kolik řádků zbývá
    prepWin() {
      const list = [], max = {};
      let n = 0, rest = 0;
      for (const e of this.prepRows) {
        const rows = this.prepGroupRows(e).length;
        if (n >= this.prepShown) { rest += e.type === 'film' ? 1 : rows + 1; continue; }
        list.push(e);
        if (e.type !== 'film') n++;
        const take = Math.min(rows, Math.max(1, this.prepShown - n));
        if (take < rows) { max[e.key] = take; rest += rows - take; }
        n += take;
      }
      return { list, max, rest };
    },
    // Stopy celé série v jejím řádku (2.20.0-dev.15, „přehled stop“ ze zadání 2.16.0): co vznikne a v kolika dílech. Počítá se jen pro série
    // a disky se seriálem, které jsou zrovna na stránce.
    prepTrackSums() {
      const out = {}, main = r => { const a = this.prepAllJobs(r); return a.find(j => j.variant === 'main') || a[0]; };
      for (const e of this.prepWin.list) {
        if (e.type === 'series') out[e.key] = this.prepTracksOf(e.rows.map(r => ({ n: (r.film || {}).ep_label || r.name, j: main(r) })));
        for (const r of this.prepGroupRows(e)) {
          if (!(r.tsum && r.tsum.series)) continue;
          out['r' + r.id] = this.prepTracksOf(this.prepAllJobs(r).filter(j => j.variant === 'episode').map(j => ({ n: this.prepEpCode((j.episode || {}).s, (j.episode || {}).e), j })));
        }
      }
      return out;
    },
    // Karty, které jsou opravdu na stránce (2.20.0-dev.5). Stav chodí každé dvě vteřiny a stránka se s ním překreslí celá – se třemi sty
    // kartami to na telefonu trvalo vteřinu. Místo ostatních drží prázdný blok (queueRest), takže posuvník sedí; dokreslí je listGrow.
    queueCards() {
      if (this.planShown) return [];
      const v = this.activeTab === 'queue' ? this.paginatedOtherJobs : this.otherJobs;
      return v.length > this.queueShown ? v.slice(0, this.queueShown) : v;
    },
    queueRest() { return this.planShown ? 0 : (this.activeTab === 'queue' ? this.paginatedOtherJobs : this.otherJobs).length - this.queueCards.length; },
    paginatedOtherJobs() {
      if (!this.enablePagination || this.perPage >= 10000) return this.otherJobs;
      const s = (this.queuePage - 1) * this.perPage;
      return this.otherJobs.slice(s, s + this.perPage);
    },
    ineffectiveExamplePath() {
      const act = this.state.settings?.ineffective_action || 'both';
      const pref = (act === 'prefix' || act === 'both') ? (this.state.settings?.ineffective_prefix || '[HIGHER_BITRATE]_') : '';
      const sub = (act === 'subfolder' || act === 'both') ? ((this.state.settings?.ineffective_subfolder || '_HIGHER_BITRATE_THAN_SOURCE') + '/') : '';
      return `/outputs/${sub}${pref}Movie (2024).mkv`;
    },
    filteredHistory() {
      return (this.historyList || []).filter(h => this.matchesJobUnifiedFilters(h));
    },
    sortedHistory() {
      const copy = [...this.filteredHistory];
      const k = this.historySortKey;
      const d = this.historySortDir === 'asc' ? 1 : -1;
      copy.sort((a, b) => {
        let va, vb;
        if (k === 'saved_bytes') {
          va = (a.src_size_bytes || 0) - (a.out_size_bytes || 0);           // kolik místa ušetřil (2.19.0-dev.7 – dřív se míchaly kb/s a bajty)
          vb = (b.src_size_bytes || 0) - (b.out_size_bytes || 0);
        } else if (k === 'completed_at') {
          va = a.completed_at ? new Date(a.completed_at).getTime() : 0;
          vb = b.completed_at ? new Date(b.completed_at).getTime() : 0;
        } else { va = a[k]; vb = b[k]; }
        if (typeof va === 'string' || typeof vb === 'string') return String(va || '').localeCompare(String(vb || ''), this.uiLang === 'cs' ? 'cs' : 'en') * d;
        return ((Number(va) || 0) - (Number(vb) || 0)) * d;
      });
      return copy;
    },
    historyTotalPages() {
      return Math.max(1, Math.ceil(this.sortedHistory.length / this.historyPerPage));
    },
    paginatedHistory() {
      const s = (this.historyPage - 1) * this.historyPerPage;
      return this.sortedHistory.slice(s, s + this.historyPerPage);
    },
    clusterStats() {
      const on = this.onlineWorkers.filter(w => w.telemetry);
      const totalCores = on.reduce((s, w) => s + (w.telemetry.cores || 0), 0);
      const weightedCpu = totalCores > 0 ? on.reduce((s, w) => s + (w.telemetry.cpu_total || 0) * (w.telemetry.cores || 1), 0) / totalCores : 0;
      const weightedHbCpu = totalCores > 0 ? on.reduce((s, w) => s + (w.telemetry.cpu_hb || 0) * (w.telemetry.cores || 1), 0) / totalCores : 0;
      const ramUsed = on.reduce((s, w) => s + (w.telemetry.ram_used_gb || 0), 0);
      const ramTotal = on.reduce((s, w) => s + (w.telemetry.ram_total_gb || 0), 0);
      const ramHb = on.reduce((s, w) => s + (w.telemetry.ram_hb_gb || 0), 0);
      return { totalCores, weightedCpu, weightedHbCpu, ramUsed, ramTotal, ramHb };
    },
    hasAnyHybridWorker() {
      return (this.state.workers || []).some(w => Boolean(w?.telemetry?.diag?.is_hybrid_cpu) || w?.power_mode === 'HYBRID_ECO');
    },
    workerChartRows() {
      const pw = this.state.analytics?.per_worker || {};
      const names = Object.keys(pw);
      if (!names.length) return [];
      const sumJobs = Math.max(1, names.reduce((s, k) => s + (pw[k].count || 0), 0));
      const maxJobs = Math.max(1, ...names.map(k => pw[k].count || 0));
      const maxSrc = Math.max(1, ...names.map(k => pw[k].src_bytes || 0));
      return names.map(name => {
        const it = pw[name] || {};
        const count = it.count || 0;
        const srcBytes = it.src_bytes || 0;
        const outBytes = it.out_bytes || 0;
        const savedPct = srcBytes > 0 ? Math.max(0, (100 - (outBytes / srcBytes) * 100)).toFixed(1) : '0.0';
        return {
          name, count,
          sharePct: Math.round((count / sumJobs) * 100),
          barPct: Math.max(4, Math.round((count / maxJobs) * 100)),
          srcBytes, outBytes, savedPct,
          srcBarPct: Math.max(4, Math.round((srcBytes / maxSrc) * 100)),
          outBarPct: srcBytes > 0 ? Math.max(2, Math.round((outBytes / maxSrc) * 100)) : 0
        };
      }).sort((a, b) => b.count - a.count);
    },
    totalSavedPct() {
      const s = this.state.analytics?.total_src_bytes || 0;
      const o = this.state.analytics?.total_out_bytes || 0;
      return s > 0 ? Math.max(0, (100 - (o / s) * 100)).toFixed(1) : '0.0';
    },
    // Monitoring (2.16.0-dev.18, N11): rychlost všech běžících převodů dohromady, kdy bude fronta hotová, vytížení grafik
    clusterSpeed() {
      const run = (this.state.queue || []).filter(q => q.status === 'IN_PROGRESS' && !this.isJobFrozenOrDiskPaused(q));
      return { fps: run.reduce((s, q) => s + (Number(q.fps_current) || 0), 0), n: run.length, workers: new Set(run.map(q => q.worker_name)).size };
    },
    queueFinish() {
      const n = (this.state.queue || []).length, sec = this.totalQueueEtaSec;
      if (!n || !(sec > 0)) return { main: n ? '–' : this.t('mon_queue_empty'), sub: n ? this.t('mon_queue_sub_n', n) : this.t('mon_queue_empty_sub') };
      return { main: this.dayText(this.queueEnd), sub: this.t('mon_queue_sub', this.daysText(sec), n) };
    },
    clusterGpus() {
      const out = [];
      this.onlineWorkers.forEach(w => this.workerGpuLoad(w).forEach(g => {
        const v = g.util != null ? g.util : g.hb;
        if (v != null) out.push({ label: this.escHtml(`${g.label} (${w.worker_name})`), val: v.toFixed(0) + '\u00a0%' });
      }));
      return out.slice(0, 3);
    },
    totalQueueEtaSec() { return Math.max(0, Math.round(this.queueEnd - this.srvNow())); },
    // ===== Chytrá fronta (2.19.0-dev.3): kdy a kde která úloha začne, počítá Manager (smart_queue.py) stejnými pravidly, jakými úlohy
    // rozděluje – job.pl = jak to bude { w worker, d procesor / grafika, s začátek, e konec, o mimo převod, n podobných, b základ odhadu,
    // y důvod }, job.sp = plán v režimu Jen plán. Časy v sekundách od epochy.
    sq() { return this.state.smart || {}; },
    sqMode() { return (this.state.settings || {}).smart_queue || this.sq.mode || 'off'; },
    sqOn() { return this.sqMode === 'on'; },
    queueEnd() {
      const run = (this.state.queue || []).filter(j => RUNNING_STATES.includes(j.status) && !j.is_paused).map(j => this.srvNow() + Number(j.eta_sec || 0));
      return Math.max(Number(this.sq.end || 0), ...run, 0);
    },
    sqBar() {
      const s = this.sq, n = (this.state.queue || []).filter(j => j.status === 'WAITING').length;
      if (this.sqMode === 'off' || !this.stateLoaded || (!n && !this.activeJobsCount)) return null;
      if (s.ok === false && s.ts) return { err: true, sub: this.t('sq_bar_err') };
      const show = this.showQueueEta && this.queueEnd > this.srvNow(), far = show && this.dayDiff(this.queueEnd) > 1;
      const out = { main: show ? this.t(s.left ? 'sq_rest_done' : 'sq_all_done', this.whenText(this.queueEnd)) : this.t('set_sq_title'), at: far ? this.dayText(this.queueEnd) : '' };
      const left = s.left ? this.t('sq_bar_left', s.left) : '';
      if (!s.n || !this.showQueueEta) return { ...out, sub: left };
      // napřed celá fronta (od půl hodiny rozdílu), potom jednotlivé filmy v průměru (od deseti minut) – autor 31. 12. 2026
      const k = this.sqOn ? 'sq_bar_on' : 'sq_bar_plan', diff = (x) => this.t(x > 0 ? 'sq_sooner' : 'sq_later', this.durText(Math.abs(x) >= 3 * 3600 ? Math.round(Math.abs(x) / 3600) * 3600 : Math.abs(x)));
      const all = Number(s.end_old) - Number(s.end_new), end = Math.abs(all) >= 1800, film = Math.abs(s.gain) >= 600;
      const cmp = end && film ? this.t(k, diff(all), diff(s.gain)) : (end ? this.t(k + '_end', diff(all)) : (film ? this.t(k + '_film', diff(s.gain)) : this.t(k + '_same')));
      return { ...out, sub: [cmp, left].filter(Boolean).join(' ') };
    },
    // Rada nad plánem (2.19.0-dev.4): worker, který teď nepracuje, by frontu zkrátil – počítá Manager (smart_queue._advise)
    sqAdvice() {
      return (this.sq.advice || []).map(a => {
        const w = (this.state.workers || []).find(x => x.worker_name === a.w), intake = a.why === 'intake';
        if (!w || (intake ? w.is_enabled : w.is_online)) return null;
        const wake = intake ? null : this.workerWake(w), why = ['sleep', 'shutdown', 'offline', 'intake'].includes(a.why) ? a.why : 'quit';
        const text = [this.t('sq_adv_' + why, a.w), a.more ? this.t('sq_adv_more', a.more) : (a.gain >= 1800 || !a.due ? this.t('sq_adv_gain', this.durText(a.gain), this.whenText(a.end)) : ''),
                      a.due ? this.t('sq_adv_due', a.due) : '',
                      wake && wake.busy ? '' : (wake && wake.fail ? this.t('wake_fail') + '.' : (a.self ? this.t('sq_adv_self') : ''))];
        return { w, wake, intake, icon: why === 'sleep' ? 'moon' : (intake ? 'intake-off' : 'power'), text: text.filter(Boolean).join(' ') };
      }).filter(Boolean);
    },
    // Plán ukazuje celou frontu – jakmile se něco hledá nebo filtruje, je vidět seznam
    queueViewNow() { return this.queueView === 'plan' && !this.hasActiveFilters ? 'plan' : 'list'; },
    planShown() { return this.activeTab === 'queue' && this.queueViewNow === 'plan' && Boolean(this.sqBar) && !this.sqBar.err; },
    // Porovnání na vlastních filmech: za jak dlouho byl průměrný film hotový a jak by to bylo opačně (počítá Manager jednou denně)
    sqCmp() {
      const c = this.sq.cmp;
      if (!c || !(c.real > 0) || !(c.other > 0)) return null;
      const top = Math.max(c.real, c.other), h = (v) => (v >= 10 ? Math.round(v) : v.toFixed(1)).toString().replace('.', this.uiLang === 'cs' ? ',' : '.') + ' h';
      const bar = (k, t, v, smart) => ({ k, t: this.t(t), v: h(v), pct: Math.max(2, 100 * v / top), smart });
      return { head: this.t('set_sq_cmp', Math.max(1, Math.round(c.days)), c.n),
        bars: c.on ? [bar('r', 'set_sq_with', c.real, true), bar('o', 'set_sq_without', c.other, false)] : [bar('r', 'set_sq_real', c.real, false), bar('o', 'set_sq_with', c.other, true)] };
    },
    activeJobsCount() { return (this.state.queue || []).filter(j => RUNNING_STATES.includes(j.status)).length; },
    // Pohled Plán: řádek na každý procesor nebo grafiku workeru, úlohy vedle sebe podle času, souběžné pod sebou
    queuePlan() {
      const now = this.srvNow(), rows = {}, nobody = [], row = (w, d) => (rows[w + '|' + d] = rows[w + '|' + d] || { w, d, list: [] });
      for (const j of this.state.queue || []) {
        const p = this.sqOn ? j.pl : j.sp, run = RUNNING_STATES.includes(j.status), four = j.res_out === '4K';
        if (run && j.worker_name) row(j.worker_name, HB_GPU_DEVICES.includes(j.enc_device) ? j.enc_device : 'cpu').list.push({ id: j.id, t: this.jobTitle(j), s: now, e: Math.max(now + 60, now + Number(j.eta_sec || 0)), run: true, four, cls: j.is_paused ? 'is-hold' : (this.jobMoving(j) ? 'is-move' : 'is-run') });
        else if (j.status === 'WAITING' && p) row(p.w, p.d).list.push({ id: j.id, t: this.jobTitle(j), s: Math.max(now, p.s), e: p.e, run: false, four, due: this.sqOn ? j.due || 0 : 0, cls: (p.s > now + 3 * 3600 ? 'is-far' : '') + (this.sqOn && j.due && p.e > j.due ? ' is-late' : '') });
        else if (j.status === 'WAITING') nobody.push(this.jobTitle(j));
      }
      const list = Object.values(rows).sort((a, b) => a.w.localeCompare(b.w) || (b.d === 'cpu') - (a.d === 'cpu') || a.d.localeCompare(b.d));
      const end = Math.max(now + 3600, ...list.flatMap(r => r.list.map(x => x.e)));
      const hours = (end - now) / 3600, px = Math.max(28, Math.min(150, 1300 / hours));                // px na hodinu; delší plán se posouvá do strany
      for (const r of list) {
        const free = [];
        for (const x of r.list.sort((a, b) => a.s - b.s || b.run - a.run || a.e - b.e)) {
          let k = free.findIndex(t => t <= x.s + 30);
          if (k < 0) k = free.length;
          free[k] = x.e;
          Object.assign(x, { k, l: (x.s - now) / 3600 * px, wd: Math.max(6, (x.e - x.s) / 3600 * px - 3) });
        }
        r.n = Math.max(1, free.length);
      }
      const step = [1, 2, 3, 6, 12, 24].find(h => h * px >= 84) || 24, ticks = [], d = new Date(now * 1000);
      d.setMinutes(0, 0, 0); d.setHours(Math.ceil((d.getHours() + 1) / step) * step);
      for (; d.getTime() / 1000 < end + 1800; d.setHours(d.getHours() + step)) {
        const day = d.getHours() === 0;
        ticks.push({ k: d.getTime(), day, l: (d.getTime() / 1000 - now) / 3600 * px, t: day ? d.toLocaleDateString(this.uiLang === 'en' ? 'en-GB' : 'cs-CZ', { weekday: 'short', day: 'numeric', month: 'numeric' }) : d.getHours() + ':00' });
      }
      return { rows: list, ticks, width: Math.ceil(hours * px) + 24, nobody, many: list.some(r => r.d !== 'cpu') };
    },
    // Předvyplněné složky, které uživatel v okně Přidat worker → Windows smazal: worker pojede přes Manager a Manager mu je
    // nedoplní (2.16.0-dev.20)
    winFoldersCleared() {
      const m = this.addWorkerModal || {}, s = this.state.settings || {};
      return [['inputs_dir', m.winInputsDir, s.win_default_inputs_dir], ['outputs_dir', m.winOutputsDir, s.win_default_outputs_dir]]
        .filter(([, v, def]) => !(v || '').trim() && (def || '').trim()).map(([k]) => k);
    },
    generatedWinInstallPsCmd() {
      const m = this.addWorkerModal || {};
      const baseUrl = (m.managerUrl || (typeof window !== 'undefined' ? window.location.origin : 'http://192.168.1.100:8383')).trim().replace(/\/+$/, '');
      const qs = new URLSearchParams();
      qs.set('name', (m.workerName || 'Win-Worker-1').trim() || 'Win-Worker-1');
      if ((m.winInputsDir || '').trim()) qs.set('inputs', m.winInputsDir.trim());
      if ((m.winOutputsDir || '').trim()) qs.set('outputs', m.winOutputsDir.trim());
      for (const k of this.winFoldersCleared) qs.set(k === 'inputs_dir' ? 'no_inputs' : 'no_outputs', '1');
      if (m.winUseCustomTemp && (m.winTempDir || '').trim()) qs.set('temp', m.winTempDir.trim());
      qs.set('autostart', m.winAutostartMode || 'after_login');
      qs.set('sleep_mode', m.winSleepMode || 'encoding');
      qs.set('wake_check', m.winWakeCheck === false ? 'false' : 'true');
      qs.set('tray_minimize', m.winTray === false ? 'false' : 'true');
      qs.set('desktop_shortcut', m.winDesktopShortcut === false ? 'false' : 'true');
      qs.set('start_menu_shortcut', m.winStartMenuShortcut === false ? 'false' : 'true');
      qs.set('lang', this.uiLang || 'en');
      if (m.includeBinaries) qs.set('binaries', 'true');
      if (m.dlToken) qs.set('dl', m.dlToken);
      const zipUrl = `${baseUrl}/api/worker/download_windows_zip?${qs.toString()}`;
      return `mkdir "%LOCALAPPDATA%\\HB_Worker" 2>nul & curl.exe -fsSL "${zipUrl}" -o "%LOCALAPPDATA%\\HB_Worker\\hb_pkg.zip" && tar.exe -xf "%LOCALAPPDATA%\\HB_Worker\\hb_pkg.zip" -C "%LOCALAPPDATA%\\HB_Worker" && del "%LOCALAPPDATA%\\HB_Worker\\hb_pkg.zip" && "%LOCALAPPDATA%\\HB_Worker\\HBWorker.exe"`;
    },
    generatedLinuxComposeYaml() {
      const m = this.addWorkerModal || {};
      const cs = this.uiLang === 'cs';
      const tz = (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'; } catch (e) { return 'UTC'; } })();
      const wName = (m.linWorkerName || 'Linux-Worker-1').trim() || 'Linux-Worker-1';
      const mgrUrl = (m.managerUrl || window.location.origin).trim().replace(/\/+$/, '');
      const inDir = (m.linInputsDir || '').trim();
      const outDir = (m.linOutputsDir || '').trim();
      const dataDir = (m.linDataDir || this.linuxAutoDataDir(wName)).trim() || this.linuxAutoDataDir(wName);
      const tmpDir = this.linuxWorkerTempDir(m.linTempDir, wName);
      const workerImage = this.state.ghcr_images?.worker || 'ghcr.io/maseklab/hb-worker:latest';
      const envTmpLine = m.linUseCustomTemp
        ? `\n      - LOCAL_TEMP_DIR=/temp                                # ${cs ? 'Vlastní složka pro dočasné soubory (Staging)' : 'Custom directory for temporary staging files'}`
        : '';
      const volInLine = inDir
        ? `      - ${inDir}:/inputs:ro          # ${cs ? 'Sdílený vstupní adresář se zdrojovými videi (jen pro čtení)' : 'Shared input directory with source videos (read-only)'}`
        : `      # - /mnt/nas/inputs:/inputs:ro          # ${cs ? 'Nezadáno: zdroj přijde přes Manager (pomalejší)' : 'Not set: the source comes through the Manager (slower)'}`;
      const volOutLine = outDir
        ? `      - ${outDir}:/outputs          # ${cs ? 'Sdílený výstupní adresář pro hotová videa' : 'Shared output directory for encoded videos'}`
        : `      # - /mnt/nas/outputs:/outputs          # ${cs ? 'Nezadáno: výsledek půjde přes Manager (pomalejší)' : 'Not set: the result goes through the Manager (slower)'}`;
      const volDataLine = `      - ${dataDir}:/data                                  # ${cs ? 'Sjednocené úložiště workeru (/data/temp, /data/binaries, /data/worker.log)' : 'Unified worker storage (/data/temp, /data/binaries, /data/worker.log)'}`;
      const volTmpLine = m.linUseCustomTemp
        ? `      - ${tmpDir}:/temp                                     # ${cs ? 'Rychlé lokální NVMe/SSD úložiště pro dočasné soubory' : 'Fast local NVMe/SSD storage for temp encoding files'}`
        : `      # - /mnt/nvme/hb_temp:/temp                           # ${cs ? 'VOLITELNÉ: Samostatný rychlý NVMe scratch disk (jinak se automaticky použije /data/temp)' : 'OPTIONAL: Separate fast NVMe scratch disk (otherwise /data/temp is used automatically)'}`;
      const sockLine = m.linMountDockerSock
        ? `\n      - /var/run/docker.sock:/var/run/docker.sock           # ${cs ? 'Automatické GHCR aktualizace z webu Managera' : 'Automatic GHCR self-updates triggered from Manager UI'}`
        : `\n      # - /var/run/docker.sock:/var/run/docker.sock         # ${cs ? 'VOLITELNÉ: Povolí automatické GHCR aktualizace kontejneru z Managera' : 'OPTIONAL: Enables automatic GHCR container self-updates from Manager'}`;
      const gpuLines = this.linuxGpuComposeLines(m, cs);
      return [
        `services:`,
        `  hb-worker-${wName.toLowerCase().replace(/[^a-z0-9_-]/g, '-')}:`,
        `    image: ${workerImage}`,
        `    container_name: hb-worker-${wName.toLowerCase().replace(/[^a-z0-9_-]/g, '-')}`,
        `    restart: unless-stopped`,
        `    environment:`,
        `      - WORKER_NAME=${wName}                                # ${cs ? 'Unikátní název tohoto workeru v clusteru' : 'Unique name of this worker in the cluster'}`,
        `      - MANAGER_URL=${mgrUrl}                               # ${cs ? 'Adresa běžícího HB Cluster Managera' : 'URL of the running HB Cluster Manager'}${envTmpLine}`,
        `      - TZ=${tz}                                            # ${cs ? 'Časové pásmo (pro správný čas v logu)' : 'Timezone (for accurate timestamps in logs)'}`,
        `    volumes:`,
        volInLine,
        volOutLine,
        volDataLine,
        `${volTmpLine}${sockLine}`,
        ...gpuLines,
        `    labels:`,
        `      - "com.centurylinklabs.watchtower.enable=false"       # ${cs ? 'Aktualizace řídí HB Manager (zabraňuje kolizi s Watchtower)' : 'Managed by HB Manager (prevents Watchtower collisions)'}`
      ].join('\n');
    },
    generatedLinuxCliCommand() {
      const m = this.addWorkerModal || {};
      const tz = (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'; } catch (e) { return 'UTC'; } })();
      const wName = (m.linWorkerName || 'Linux-Worker-1').trim() || 'Linux-Worker-1';
      const cName = `hb-worker-${wName.toLowerCase().replace(/[^a-z0-9_-]/g, '-')}`;
      const mgrUrl = (m.managerUrl || window.location.origin).trim().replace(/\/+$/, '');
      const inDir = (m.linInputsDir || '').trim();
      const outDir = (m.linOutputsDir || '').trim();
      const rawDataDir = (m.linDataDir || this.linuxAutoDataDir(wName)).trim() || this.linuxAutoDataDir(wName);
      const cliDataDir = rawDataDir.startsWith('./') ? `$(pwd)/${rawDataDir.slice(2)}` : (rawDataDir === '.' ? '$(pwd)' : rawDataDir);
      const tmpDir = this.linuxWorkerTempDir(m.linTempDir, wName);
      const workerImage = this.state.ghcr_images?.worker || 'ghcr.io/maseklab/hb-worker:latest';
      const parts = [
        `docker run -d --name ${cName} --restart unless-stopped`,
        `-e WORKER_NAME="${wName}"`,
        `-e MANAGER_URL="${mgrUrl}"`,
        `-e TZ="${tz}"`,
        `-v "${cliDataDir}:/data"`
      ];
      if (m.linUseCustomTemp) {
        parts.push(`-e LOCAL_TEMP_DIR="/temp"`, `-v "${tmpDir}:/temp"`);
      }
      if (inDir) parts.push(`-v "${inDir}:/inputs:ro"`);      // bez složek jde všechno přes Manager
      if (outDir) parts.push(`-v "${outDir}:/outputs"`);
      if (m.linMountDockerSock) {
        parts.push(`-v /var/run/docker.sock:/var/run/docker.sock`);
      }
      if (this.linGpuOn(m, 'intel')) {
        parts.push(`--device /dev/dri:/dev/dri`);
        if (m.linGpuPerfmon) parts.push(`--cap-add PERFMON`);
      }
      if (this.linGpuOn(m, 'nvidia')) parts.push(`--gpus all`);
      parts.push(`--label "com.centurylinklabs.watchtower.enable=false"`, workerImage);
      return parts.join(' ');
    },
    parsedChangelogSections() {
      const raw = this.changelogText || '';
      if (!raw.trim()) return [];
      const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
      const fmt = (s) => esc(s)
        .replace(/\*\*(.+?)\*\*/g, '<strong class="text-white font-bold">$1</strong>')
        .replace(/`([^`]+)`/g, '<code class="bg-slate-950 text-sky-300 border border-slate-700 px-1.5 py-0.5 rounded font-mono text-xs">$1</code>');

      const blocks = [];
      let curTitle = '';
      let curLines = [];

      for (const ln of raw.split(/\r?\n/)) {
        const t = ln.trim();
        if (t.startsWith('## ')) {
          if (curTitle) blocks.push({ title: curTitle, lines: curLines });
          curTitle = t.slice(3).trim();
          curLines = [];
        } else if (curTitle) {
          curLines.push(t);
        }
      }
      if (curTitle) blocks.push({ title: curTitle, lines: curLines });

      return blocks.map(b => {
        let html = '';
        let inUl = false;
        for (const t of b.lines) {
          if (!t) { if (inUl) { html += '</ul>'; inUl = false; } continue; }
          if (t.startsWith('### ')) {
            if (inUl) { html += '</ul>'; inUl = false; }
            html += `<h3 class="text-xs font-bold uppercase tracking-wider text-emerald-400 mt-3 mb-1.5 px-1">${fmt(t.slice(4))}</h3>`;
          } else if (t.startsWith('- ')) {
            if (!inUl) { html += '<ul class="space-y-2 pl-3 my-2">'; inUl = true; }
            html += `<li class="text-sm text-slate-300 leading-relaxed flex items-start gap-2.5"><span class="text-sky-400 font-bold mt-1">•</span><span class="flex-1">${fmt(t.slice(2))}</span></li>`;
          } else {
            if (inUl) { html += '</ul>'; inUl = false; }
            html += `<p class="text-sm text-slate-400 leading-relaxed">${fmt(t)}</p>`;
          }
        }
        if (inUl) html += '</ul>';
        return { title: b.title, html };
      });
    },
    // ---- Rozšířené možnosti v Nastavení (2.17.0-dev.11)
    setS() { return (this.state && this.state.settings) || {}; },
    setAdv() { return this.setAdvPref || this.setAdvPeek; },
    setProfile() { return this.videoProfileValues(this.videoProfile === 'handbrake' ? 'handbrake' : 'recommended'); },
    // tabulka „Který preset kdy“ upravená jinak než přepínačem kodeku (H.265 / AV1 a odkud je zrno)
    prepTableEdited() {
      const t = this.prepTable, base = k => String(k || '').replace(/^hbc:AV1 /, 'hbc:').replace(/ Original Grain$/, '');
      return this.prepTableCodec === '' || PREP_TABLE_RES.some(r => PREP_TABLE_KINDS.some(k => base(t[r][k]) !== PREP_TABLE_DEFAULT[r][k]));
    },
    setAdvInfo() {
      const l = SET_ADV[this.state.settingsSection] || [];
      return { total: l.length, changed: l.filter(x => { try { return x[2](this); } catch (e) { return false; } }).map(x => ({ k: x[0], name: this.t(x[1]) })) };
    },
    toolsetNeedsHand() { const s = this.state.toolset || {}; return Boolean(s.error || s.check_error); },   // bez internetu je ruční nahrání jediná cesta
    settingsNavItems() {
      return [
        { id: 'general', icon: 'sliders', label: this.t('set_nav_general'), desc: this.t('set_nav_general_sub') },
        { id: 'appearance', icon: 'eye', label: this.t('set_nav_appearance'), desc: this.t('set_nav_appearance_sub') },
        { id: 'video', icon: 'film', label: this.t('set_nav_video'), desc: this.t('set_nav_video_sub') },
        { id: 'prep', icon: 'list', label: this.t('set_nav_prep'), desc: this.t('set_nav_prep_sub') },
        { id: 'smb', icon: 'folder', label: this.t('set_nav_smb'), desc: this.t('set_nav_smb_sub') },
        { id: 'binaries', icon: 'wrench', label: this.t('set_nav_binaries'), desc: this.t('set_nav_binaries_sub') },
        { id: 'security', icon: 'shield', label: this.t('set_nav_security'), desc: this.t('set_nav_security_sub') },
        { id: 'about', icon: 'info', label: this.t('set_nav_about'), desc: this.t('set_nav_about_sub') }
      ];
    },
    statsWorkersList() {
      const raw = this.state.analytics?.stats_workers;
      if (Array.isArray(raw) && raw.length > 0) return raw;
      const pw = this.state.analytics?.per_worker || {};
      const list = Object.keys(pw).map(wn => ({
        worker_name: wn,
        count: Number(pw[wn]?.count || 0),
        src_bytes: Number(pw[wn]?.src_bytes || 0),
        out_bytes: Number(pw[wn]?.out_bytes || 0)
      }));
      list.sort((a, b) => (a.worker_name === 'Unknown' ? 0 : 1) - (b.worker_name === 'Unknown' ? 0 : 1) || (b.count - a.count) || a.worker_name.localeCompare(b.worker_name));
      return list;
    },
    headerClusterUpdateNotice() {
      // Během aktualizace štítek nad názvem neukazujeme: průběh je v pruhu pod záložkami (vidět ve všech záložkách)
      // a měnící se text štítku jen poskakoval do šířky (rozhodnutí autora 2026-11-17)
      if (this.otaActive) return null;
      if (this.state.github_updater?.update_available && !this.state.settings?.auto_update_cluster) {
        return {
          id: 'cluster_upd',
          // čitelnost: tmavší fialová (vyšší kontrast s bílou), polotučné písmo, pulzuje jen záře kolem – text zůstává plně ostrý
          cls: 'bg-violet-700 hover:bg-violet-600 text-white text-xs font-semibold tracking-wide shadow ring-1 ring-violet-300/80',
          pulseCls: 'hb-upd-glow',
          dotCls: '',
          icon: 'arrow-up',
          text: `${this.t('hdr_update_cluster_btn')} v${this.state.github_updater.remote_version || this.state.manager_version}`,
          // mobil: plný text se nevejde (přetékal přes čip workerů) → krátce „Aktualizovat“, verze je v bublině / po klepnutí
          shortText: this.t('hdr_update_short'),
          title: '',
          action: 'trigger_update',
          disabled: this.isUpdatingFromGitHub || this.updateWaitActive
        };
      }
      if (this.stateLoaded && !this.showOnboardingModal && (this.state.workers || []).length === 0) {
        return {
          id: 'onboarding_wizard',
          cls: 'bg-sky-500/95 hover:bg-sky-400 text-slate-950 text-xs font-black shadow ring-1 ring-sky-300',
          dotCls: '',
          icon: 'compass',
          text: this.t('hdr_setup_wizard_badge'),
          shortText: this.t('hdr_setup_wizard_short'),
          title: this.t('hdr_setup_wizard_tip'),
          action: 'open_onboarding',
          disabled: false
        };
      }
      return null;
    },
    // Řádky systémových úloh: aktualizace workerů (počítá Manager – system_tasks) a worker, který čeká na nástroje
    systemTasks() {
      if (this.filterStatus !== 'ALL' && this.filterStatus !== 'ACTIVE') return [];
      const out = [];
      for (const x of (this.state.system_tasks || [])) {
        if (x.k !== 'upd') continue;
        const to = 'v' + (x.to || '?');
        const r = { key: 'u' + x.worker, worker: x.worker, st: x.st, tone: x.st === 'done' ? 'done' : 'upd', icon: x.st === 'done' ? 'check' : 'arrow-up',
          tag: this.t('sys_upd_tag'), busy: x.st === 'run' || x.st === 'restart', pct: null, right: '' };
        if (x.st === 'wait') {
          const eta = this.sysWorkerEta(x.worker);
          r.title = this.t('sys_upd_wait', to);
          r.tip = this.t('sys_upd_wait_sub');
          r.right = eta > 0 ? this.t('sys_upd_wait_eta', x.jobs, this.formatSecondsHM(eta)) : this.t('sys_upd_wait_n', x.jobs);
        } else if (x.st === 'run') {
          r.title = this.t('sys_upd_run', to);
          r.text = this.t('sys_upd_ph_' + (x.phase || 'any'));
          r.pct = x.phase === 'download' && x.pct != null ? x.pct : null;
          r.right = r.pct != null ? r.pct + ' %' : this.formatSecondsHMS(x.age || 0);
        } else if (x.st === 'restart') {
          r.title = this.t('sys_upd_restart', to);
          r.tip = this.t('sys_upd_restart_sub');
          r.right = this.formatSecondsHMS(x.age || 0);
        } else { r.title = this.t('sys_upd_done', to); r.text = ''; }
        out.push(r);
      }
      for (const w of (this.state.workers || [])) {
        if (!w.is_online || !w.waits_for_tools) continue;
        out.push({ key: 't' + w.worker_name, worker: w.worker_name, st: 'tools', tone: 'tools', icon: 'download', tag: this.t('sys_tools_tag'),
          title: this.t('sys_tools_title'), tip: this.t('sys_tools_sub'), busy: Boolean(w.tools_syncing), pct: null, right: '' });
      }
      return out;
    },
    bulkBtns() { return this.sqOn ? this.bulkBarBtns.filter(b => !b.act.startsWith('to_')) : this.bulkBarBtns; },
    cardMoveButtons() { return this.isMobileSettings ? this.moveButtons.filter(m => m.act === 'up' || m.act === 'down') : this.moveButtons; },
    mobileHeaderNotices() { return [this.headerClusterUpdateNotice].filter(Boolean).concat(this.headerOperationalNotices); },
    // NAS nestíhá / téměř plný svazek (2.17.0-dev.3)
    nasStall() {
      const s = this.state?.nas_stall;
      if (!s || !s.since) return null;
      const now = Number(this.state?.server_time || 0) || Math.floor(Date.now() / 1000);
      return { since: s.since, where: s.where || 'data', secs: Math.max(0, now - Number(s.since)) };
    },
    nasLowVols() { return (this.state?.nas_volumes || []).filter(v => v && v.low && v.total_gb > 0); },
    headerOperationalNotices() {
      const items = [], rank = (n) => (/rose/.test(n.cls) ? 0 : (/amber/.test(n.cls) ? 1 : 2));       // červená, oranžová, modrá
      if (this.nasStall) {
        items.push({
          id: 'nas_stall',
          cls: 'bg-rose-600 hover:bg-rose-500 text-white font-mono font-bold',
          icon: 'alert',
          text: this.t('hdr_nas_stall', this.formatElapsedShort(this.nasStall.secs)),
          title: this.t('nas_stall_sub'),
          action: 'open_storage',
          disabled: false
        });
      }
      if (this.nasLowVols.length && !this.nasStall) {      // v hlavičce jen jeden štítek NASu (pruhy v obsahu ukážou oba)
        const v = this.nasLowVols[0];
        items.push({
          id: 'nas_low',
          cls: 'bg-amber-500 hover:bg-amber-400 text-slate-950 font-mono font-bold',
          icon: 'alert',
          text: this.t('hdr_nas_low', this.nasPct(v.free_pct)),
          title: this.nasLowText(v),
          action: 'open_storage',
          disabled: false
        });
      }
      if (this.secWkPending.length > 0) {
        items.push({
          id: 'wk_pending',
          cls: 'bg-amber-500 hover:bg-amber-400 text-slate-950 font-mono font-bold',
          icon: 'shield',
          text: this.t('hdr_wk_pending', this.secWkPending.length),
          title: '',
          action: 'open_workers_pending',
          disabled: false
        });
      }
      if (this.state.output_storage?.is_low_space || this.totalWaitingDiskCount > 0) {
        items.push({
          id: 'disk',
          cls: 'bg-amber-500 hover:bg-amber-400 text-slate-950 font-mono font-bold',
          icon: 'alert',
          text: `${this.t('output_disk_hdr')}: ${this.state.output_storage?.free_gb || 0} GB ${this.t('free_lbl')}${this.totalWaitingDiskCount > 0 ? ' (' + this.totalWaitingDiskCount + '×)' : ''}`,
          title: '',
          action: 'open_disk_hold',
          disabled: false
        });
      }
      if (this.toolsetDownloading) {
        items.push({
          id: 'build',
          cls: 'bg-sky-600/90 hover:bg-sky-500 text-white font-mono font-bold',
          icon: 'download',
          text: `${this.t('ts_downloading_short')} (${this.toolsetProgressPct}%)`,
          title: '',
          action: 'open_binaries',
          disabled: false
        });
      } else if (this.missingBinariesCount > 0) {
        items.push({
          id: 'missing_tools',
          cls: 'bg-rose-600 hover:bg-rose-500 text-white font-mono font-bold',
          icon: 'alert',
          text: `${this.t('missing_tools_hdr')} (${this.missingBinariesCount})`,
          title: '',
          action: 'open_binaries',
          disabled: false
        });
      } else if (this.anyToolNeedsUpdate) {
        items.push({
          id: 'upd_tools',
          cls: 'bg-amber-400 hover:bg-amber-300 text-slate-950 font-mono font-bold',
          icon: 'arrow-up-circle',
          text: `${this.t('update_tools_hdr')}: ${this.state.toolset?.newest?.set || ''}`,
          title: this.toolsetVersionsText(this.state.toolset?.newest),
          action: 'open_binaries',
          disabled: false
        });
      }
      return items.sort((a, b) => rank(a) - rank(b));
    },
    // Pod nápisem HB Manager je místo na jeden řádek: nejdůležitější upozornění, ostatní pod „+N“ (kliknutí ukáže další)
    headerNotice() { const v = this.headerOperationalNotices; return v[this.hdrNotice % (v.length || 1)] || null; }
  },
  watch: {
    prepCleanOne(v) { if (v && this.prepCleanOpen) this.prepCleanClose(); },   // zbyl jen jeden druh: nabídka už nemá smysl
    prepBusy(m) {
      if (!m.size) { if (this.prepBatch.length) this.prepBatch = []; return; }
      const b = new Set(this.prepBatch), n = b.size;
      for (const id of m.keys()) b.add(id);
      if (b.size > n) this.prepBatch = [...b];
    },
    themeNow() { this.applyTheme(); },
    // 2.16.0-dev.18 (N11): po změně zdrojů, hledání a filtrů se počítadlo nových řádků počítá znovu
    logsFilterSig() { this.logsNewCount = 0; this.logsShown = LOGS_PAGE; this.confirmingClearLogs = false; if (this.logsAutoScroll && !this.logsUserScrolled) this.scrollLogsToBottom(); },
    // mobil: lišta výběru se u nového výběru ukáže zase sbalená (2.16.0-dev.18, N10)
    selDockTab() { this.selDockMore = false; },
    // S10 (2.16.0-dev.16, REV-R2): hledání v Přípravě filtruje 150 ms po posledním znaku (při stovkách zdrojů se tabulka
    // nepřekresluje po každém písmenu); smazání hledání platí hned
    prepQ: {
      flush: 'sync',
      handler(v) {
        clearTimeout(this._prepQTimer);
        if (!String(v || '').trim()) { this.prepQLive = v || ''; return; }
        this._prepQTimer = setTimeout(() => { this.prepQLive = this.prepQ; }, PREP_Q_DEBOUNCE_MS);
      }
    },
    'addWorkerModal.linWorkerName'(nv, ov) {
      // the suggested data folder follows the worker name (each worker needs its own /data); a typed folder stays
      const m = this.addWorkerModal;
      const n = this.normalizeWorkerName(nv);
      if (m.linDeployMode !== 'compose' && this.isLinuxAutoDataDir(m.linDataDir, ov)) m.linDataDir = this.linuxAutoDataDir(n);
      if (n !== nv) m.linWorkerName = n;   // diakritika / mezery se opraví rovnou při psaní
    },
    'addWorkerModal.workerName'(nv) {
      const n = this.normalizeWorkerName(nv);
      if (n !== nv) this.addWorkerModal.workerName = n;
    },
    canDragReorder(val) {
      if (QUEUE_SORT.s) QUEUE_SORT.s.option('disabled', !val);
    },
    // náhledy v editoru (2.16.0-dev.7): jiný titul → jiné snímky; „Po převodu“ se při změně rozměrů složí znovu
    'ed.task.Title'(nv, ov) {
      if (this.ed.open && ov != null && nv !== ov) this.edFramesLoad();
    },
    edGeoSig(nv, ov) {
      if (!nv || !ov || nv === ov) return;
      const fr = this.ed.fr;
      this._edBigCache = new Map();          // 2.16.0-dev.17 (N4): snímky Po převodu se starými rozměry už neplatí
      if (fr.big && this.edBigView() === 'result') {
        clearTimeout(this._edGeoTimer);
        this._edGeoTimer = setTimeout(() => this.edFrameBigLoad(), 500);
      }
    },
    edTrySig(nv, ov) {
      const fr = this.ed.fr;
      if (!nv || !ov || nv === ov || !fr.real) return;
      fr.tryBusy = {}; fr.tryErr = ''; fr.tryAll = -1;
      clearTimeout(this._edTryTimer);
      this._edTryTimer = setTimeout(() => this.edTryLoad(), 1000);      // posuvník RF: až se zastaví
    }
  },
  methods: {
    t(key, ...args) {
      const dict = (window.HB_LOCALES && window.HB_LOCALES[this.uiLang]) ? window.HB_LOCALES[this.uiLang] : (window.HB_LOCALES?.en || {});
      let s = dict[key] || (window.HB_LOCALES?.en?.[key]) || key;
      if (args.length > 0 && typeof s === 'string') {
        s = s.replace(/\{(\d+)\}/g, (m, i) => (i < args.length ? args[i] ?? '' : m));      // najednou – název filmu smí obsahovat „{1}“
      }
      return s;
    },
    // Plynulý průběh běžících úloh (2.14.0-dev.15): worker posílá stav jednou za 5 s, takže rychlý převod na grafice
    // „poskakoval“ po ~5 %. Mezi hlášeními se procenta, uplynulý čas a ETA dopočítávají rychlostí podle ETA z HandBrake
    // a plynule se dorovnávají k odhadu (bez zastavení u hlášení, nikdy zpět, nejvýš ~6 s dopředu). Jen zobrazení –
    // worker, Manager ani log se nemění. Přepočet jednou za tik (progTick), ať nezáleží na počtu volání v šabloně.
    // Po návratu na stránku se nic nedorovnává (2.16.0-dev.22): skrytá záložka prohlížeče má stav starý až minutu, takže se
    // hned ukáže odhad podle rychlosti převodu a s prvním novým stavem přesná hodnota – dřív procenta po návratu pár vteřin
    // dojížděla třeba o dvacet. Stejně i po přepnutí z jiné záložky Manageru.
    _jobLive(job) {
      void this.progTick;                       // překreslení každých 500 ms (timer v mounted)
      if (!this._progSm) this._progSm = new Map();
      if (!job || job.status !== 'IN_PROGRESS' || this.isJobFrozenOrDiskPaused(job)) {
        if (job) this._progSm.delete(job.id);
        return null;
      }
      const now = Date.now();
      const p = Math.max(0, Math.min(100, Number(job.progress) || 0));
      const e = Math.max(0, Number(job.elapsed_sec) || 0);
      const eta = Math.max(0, Number(job.eta_sec) || 0);
      let s = this._progSm.get(job.id);
      if (!s || p < s.p - 1) {                  // nová úloha nebo spuštěná znovu od začátku
        s = { p, tp: now, e, eta, te: now, shown: p, elShown: e, last: now, tick: this.progTick, now, lim: 6, seq: this._stateSeq, est: false };
        this._progSm.set(job.id, s);
        return s;
      }
      if (p !== s.p) { s.p = p; s.tp = now; }
      if (e !== s.e) { s.e = e; s.eta = eta; s.te = now; }
      const back = now - s.last > 3000;           // stránka průběh mezitím nepočítala (byla skrytá nebo na jiné záložce)
      const exact = s.est && s.seq !== this._stateSeq;   // po odhadu ze starého stavu přišel nový
      if (s.tick !== this.progTick || back || exact) {
        const d = Math.max(0, Math.min(2, (now - s.last) / 1000));
        const age = (now - s.tp) / 1000;          // stáří posledního hlášení (normálně do ~7 s: 5 s worker + 2 s dotaz)
        const rate = s.eta > 0 ? (100 - s.p) / s.eta : (s.e > 5 && s.p > 0 ? s.p / s.e : 0);   // % za sekundu
        if (back || exact) {
          const old = Math.max(0, (now - (this._stateAt || now)) / 1000 - 3);   // jak dlouho se stránka Manageru neptala
          s.lim = 6 + Math.min(90, old);
          s.est = old > 0;
          s.shown = Math.min(99.9, s.p + rate * Math.min(s.lim, age));
          s.elShown = s.e + Math.min(s.lim, (now - s.te) / 1000);
        } else {
          const target = s.p + rate * Math.min(6, age);
          const nat = s.shown + rate * Math.max(0, Math.min(1, (8 - age) / 2)) * d;   // bez hlášení se po 6–8 s zastaví
          // dorovnání k odhadu: dopředu rychleji (0,5), při náskoku jen zpomalit (0,25) – nikdy zpět, bez skoků
          s.shown = Math.min(99.9, Math.max(s.shown, nat + (target > nat ? 0.5 : 0.25) * (target - nat)));
          s.elShown = Math.max(s.elShown, s.e + Math.min(6, (now - s.te) / 1000));
        }
        s.seq = this._stateSeq;
        s.last = now;
        s.tick = this.progTick;
      }
      s.now = now;
      return s;
    },
    // Krok HandBrake (2.15.0-dev.17): úloha s hledáním titulků nebo dvěma průchody běží ve víc krocích, u části filmu může
    // HandBrake hledat začátek úseku – procenta i ETA platí jen pro právě běžící krok. null = jediný krok / starší worker.
    jobStep(job) {
      const s = job?.status === 'IN_PROGRESS' ? job?.hb_task : null;
      if (!s || typeof s !== 'object') return null;
      const n = Number(s.n) || 0, of = Number(s.of) || 0;
      const kind = ['scan', 'analysis', 'encode', 'seek'].includes(s.kind) ? s.kind : '';
      if (of <= 1 && kind !== 'seek') return null;
      const last = kind !== 'seek' && n > 0 && n === of;
      const name = this.t('job_step_' + (kind || 'other'));
      return { kind, n, of, last, text: of > 1 ? `${name} ${n}/${of}` : name, tip: this.t('job_step_tip_' + (kind || 'other')) };
    },
    jobProg(job) {
      if (job && job.turn) return 0;
      const s = this._jobLive(job);
      return s ? s.shown : Math.max(0, Math.min(100, Number(job?.progress) || 0));
    },
    jobElapsedLive(job) {
      const s = this._jobLive(job);
      return s ? Math.floor(s.elShown) : (Number(job?.elapsed_sec) || 0);
    },
    jobEtaLive(job) {
      const s = this._jobLive(job);
      return s ? Math.max(0, Math.ceil(s.eta - Math.min(s.lim, (s.now - s.te) / 1000))) : (Number(job?.eta_sec) || 0);
    },
    _progTickRun() {
      if (document.hidden || !['queue', 'monitoring'].includes(this.activeTab)) return;
      const live = (this.state?.queue || []).filter(j => j.status === 'IN_PROGRESS' && !this.isJobFrozenOrDiskPaused(j));
      if (this._progSm && this._progSm.size) {
        const ids = new Set(live.map(j => j.id));
        Array.from(this._progSm.keys()).forEach(id => { if (!ids.has(id)) this._progSm.delete(id); });
      }
      if (live.length) this.progTick++;
    },
    // Návrat na stránku (záložka prohlížeče byla skrytá nebo počítač spal): hned nový stav, a dokud se nevykreslí,
    // ukazatele neanimovat (třída hb-snap) – jinak by viditelně dojížděly ze staré hodnoty na novou (2.16.0-dev.22).
    onPageBack() {
      document.documentElement.classList.add('hb-snap');
      this._backAt = Date.now();
      clearTimeout(this._backTimer);
      this._backTimer = setTimeout(() => this.pageBackDone(true), 2500);   // Manager neodpovídá
      this.progTick++;
      // dotaz rozdělaný ještě před uspáním počítače už neodpoví a nový by čekal, až vyprší (8 s)
      if (this.isFetchingState && Date.now() - (this._stateAskAt || 0) > 2000) this._stateCtrl?.abort();
      this.fetchState(true);
      if (this.activeTab === 'prep' || this.prepActiveCount > 0) {
        this._backPrep = true;
        this.prepFetch(false).finally(() => { this._backPrep = false; this.prepSchedule(); this.pageBackDone(); });
      }
    },
    pageBackDone(force = false) {
      if (!this._backAt || (!force && (this._backPrep || (this._stateAt || 0) < this._backAt))) return;   // ještě něco chybí
      this._backAt = 0;
      clearTimeout(this._backTimer);
      this.$nextTick(() => requestAnimationFrame(() => requestAnimationFrame(() => document.documentElement.classList.remove('hb-snap'))));
    },
    // Karta běžící úlohy oranžově (čeká na disk, pozastavená) – ne hotový film odhlášeného workeru (2.16.0-dev.31)
    jobHeldWarn(job) {
      return Boolean(job) && ((job.status === 'WAITING_DISK' && !job.held_for_worker) || this.isJobFrozenOrDiskPaused(job));
    },
    isJobFrozenOrDiskPaused(job) {
      if (!job) return false;
      if (job.is_paused) return true;
      const hr = String(job.disk_hold_reason || '');
      return hr.startsWith('PAUZA') || hr.startsWith('PAUSED') || hr.startsWith('POZASTAVENO');
    },
    retryTooltip(job) {
      const cnt = Number(job?.attempt_count || 0);
      if (cnt <= 0) return '';
      const errTxt = (this.jobErrInfo(job) ? '' : (this.translateError(job) || job?.error_detail)) || this.t('err_prev_attempt_failed');
      return this.t('retry_tooltip_fmt', cnt, errTxt);
    },
    buildHistorySvgPoints(histArr, key, maxVal = 100.0, width = 360, height = 56) {
      const list = Array.isArray(histArr) ? histArr : [];
      if (list.length < 2) {
        return { line: `0,${height} ${width},${height}`, area: `0,${height} ${width},${height} ${width},${height} 0,${height}` };
      }
      const effMax = Math.max(1.0, Number(maxVal) || 100.0);
      const stepX = width / Math.max(1, list.length - 1);
      const pts = list.map((item, idx) => {
        const val = Math.max(0.0, Math.min(effMax, Number(item?.[key] || 0.0)));
        const x = (idx * stepX).toFixed(1);
        const y = (height - (val / effMax) * (height - 6) - 3).toFixed(1);
        return `${x},${y}`;
      });
      const lineStr = pts.join(' ');
      const areaStr = `0,${height} ${lineStr} ${width},${height}`;
      return { line: lineStr, area: areaStr };
    },
    // Ruční nahrání sady (bez internetu, 2.15): archiv platformy z vydání tools-… (+ volitelně tools.json téže sady)
    pickToolsetJson(ev) {
      this.toolsetUploadJson = ev?.target?.files?.[0] || null;
    },
    async uploadToolsetArchive(ev) {
      const f = ev?.target?.files?.[0];
      if (!f) return;
      this.isUploadingToolset = true;
      try {
        const fd = new FormData();
        fd.append('file', f);
        if (this.toolsetUploadJson) fd.append('tools_json', this.toolsetUploadJson);
        const r = await this.apiFetch('/api/v2/toolset/upload', { method: 'POST', body: fd }, 0);
        const d = await r.json().catch(() => ({}));
        if (r.ok) {
          const res = d.result || {};
          this.toast(this.t(res.verified ? 'toast_ts_uploaded' : 'toast_ts_uploaded_unverified', res.set || '?', this.toolsetPlatformLabel(res.platform)), res.verified ? 'success' : 'warn');
          this.applyToolsetPayload(d);
          this.fetchState(true);
        } else {
          this.toast(d.detail || this.t('toast_ts_upload_failed'), 'error');
        }
      } catch (e) {
        this.toast(this.t('toast_ts_upload_failed'), 'error');
      } finally {
        this.isUploadingToolset = false;
        if (ev?.target) ev.target.value = '';
      }
    },
    async apiFetch(url, opts = {}, timeoutMs = 20000) {
      // Jednotný obal pro všechna API volání: při krátkém restartu Managera (recreate
      // kontejneru, výpadek sítě) nikdy nevyhodí neošetřenou výjimku do konzole a vrátí
      // objekt kompatibilní s Response ({ ok: false, status: 0, json() }).
      const ctrl = (timeoutMs > 0 && !opts.signal) ? new AbortController() : null;
      const tid = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
      try {
        const res = await fetch(url, ctrl ? { ...opts, signal: ctrl.signal } : opts);
        // zapnuté přihlášení a vypršelá / odebraná relace → na přihlašovací stránku (jen jednou)
        if (res.status === 401 && !window._hbAuthRedirect && String(url).startsWith('/api/') && !String(url).startsWith('/api/auth/')) {
          window._hbAuthRedirect = true;
          window.location.href = '/login?next=' + encodeURIComponent(window.location.pathname + window.location.search);
        }
        // stránka otevřená pod názvem, který není povolený (po aktualizaci, po odebrání názvu) → stránka s vysvětlením (jen jednou)
        if (res.status === 403 && res.headers.get('X-HB-Name') && !window._hbAuthRedirect) {
          window._hbAuthRedirect = true;
          window.location.reload();
        }
        return res;
      } catch (e) {
        return { ok: false, status: 0, statusText: String(e && e.name || 'NetworkError'), json: async () => ({}), text: async () => '' };
      } finally {
        if (tid) clearTimeout(tid);
      }
    },
    async checkGhcrUpdate(force = true, silent = false) {
      this.isCheckingGitHub = true;
      try {
        const r = await this.apiFetch('/api/v2/system/update_check', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ force })
        });
        if (r.ok) {
          const d = await r.json().catch(() => ({}));
          this.state.github_updater = d.github_updater || {};
          if (silent) return;
          if (this.state.github_updater.last_error) {
            this.toast(this.state.github_updater.last_error, 'warn');
          } else if (this.state.github_updater.update_available) {
            this.toast(this.t('toast_gh_new_ver', this.state.github_updater.remote_version || this.state.manager_version));
          } else {
            this.toast(this.t('toast_gh_uptodate', this.state.manager_version));
          }
        } else if (!silent) {
          this.toast(this.t('toast_mgr_unreachable'), 'warn');
        }
      } finally {
        this.isCheckingGitHub = false;
      }
    },
    async triggerClusterUpdate() {
      if (this.isUpdatingFromGitHub) return;
      // na jedno kliknutí (autor 15. 12. 2026): rozpracované převody běží dál a nic se neztratí; v 2.16.0-dev.15 až dev.17
      // chtěla dvě kliknutí a výzva se objevila na opačné straně obrazovky
      this.isUpdatingFromGitHub = true;
      this.otaClientStart = Date.now();
      this.otaNow = Date.now();
      this.otaWentDown = false;
      const startVer = this.state.manager_version;
      const r = await this.apiFetch('/api/v2/system/update_apply', { method: 'POST' });
      if (!r.ok) {
        const err = await r.json().catch(() => ({}));
        this.toast(err.detail || this.t('toast_update_failed'), 'error');
        this.isUpdatingFromGitHub = false;
        this.otaClientStart = 0;
        return;
      }
      this.toast(this.t('toast_update_pulling'));
      this.waitForManagerRecreateAndReload(startVer);
    },
    async waitForManagerRecreateAndReload(startVer) {
      // Fáze 1: Manager stahuje obraz a přetváří vlastní kontejner. Polling živého postupu
      // (/api/selfupdate/status), detekce výpadku a návratu Managera -> reload s cache-busting parametrem.
      this.updateWaitActive = true;
      if (!this.otaClientStart) this.otaClientStart = Date.now();
      const deadline = Date.now() + 15 * 60 * 1000;
      let wentDown = false;
      while (Date.now() < deadline) {
        await new Promise(res => setTimeout(res, 1500));
        this.otaNow = Date.now();
        const r = await this.apiFetch('/api/selfupdate/status', { cache: 'no-store' }, 5000);
        if (!r.ok) { wentDown = true; this.otaWentDown = true; continue; }
        const d = await r.json().catch(() => ({}));
        const gu = d.github_updater || {};
        this.state.github_updater = gu;
        if ((d.manager_version && d.manager_version !== startVer) || (wentDown && !gu.updating)) {
          this.otaWentDown = false;
          this.toast(this.t('toast_update_done_reload'));
          setTimeout(() => { window.location.href = window.location.pathname + '?v=' + Date.now(); }, 1200);
          return;
        }
        if (!gu.updating && (gu.phase === 'error' || gu.phase === 'unchanged')) {
          this.toast(gu.last_error || this.t('toast_update_failed'), gu.phase === 'unchanged' ? 'warn' : 'error');
          break;
        }
      }
      this.updateWaitActive = false;
      this.isUpdatingFromGitHub = false;
      this.otaWentDown = false;
      this.otaClientStart = 0;
    },
    nasPct(p) {
      const n = Number(p || 0);
      const txt = n < 1 ? n.toFixed(2) : (n < 10 ? n.toFixed(1) : String(Math.round(n)));
      return this.uiLang === 'cs' ? txt.replace('.', ',') : txt;
    },
    nasSize(gb) {
      const n = Number(gb || 0);
      const txt = n >= 1024 ? (n / 1024).toFixed(1) + ' TB' : (n >= 100 ? String(Math.round(n)) : n.toFixed(1)) + ' GB';
      return this.uiLang === 'cs' ? txt.replace('.', ',') : txt;
    },
    nasDirs(v) {
      const d = (v && v.dirs) || [];
      return d.length > 1 ? this.t('nas_dirs_both') : (d[0] === 'inputs' ? 'Inputs' : 'Outputs');
    },
    nasLowText(v) { return this.t('nas_low_text', this.nasDirs(v), this.nasSize(v.free_gb), this.nasSize(v.total_gb), this.nasPct(v.free_pct)); },
    formatElapsedShort(sec) {
      const s = Math.max(0, Math.round(Number(sec) || 0));
      if (s < 60) return `${s} s`;
      return `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')} s`;
    },
    updateDynamicFavicon() {
      try {
        const totalRemaining = this.totalActiveCount + this.totalWaitingCount + this.totalWaitingDiskAll;
        const lowDiskCrit = Boolean(this.state.output_storage?.is_low_space);
        const hasErr = (this.logoErrReasons.length > 0) || lowDiskCrit;
        const hasGhUpd = Boolean(this.state.github_updater?.update_available);
        const hasWrkOrToolUpd = (this.outdatedWorkersCount > 0) || Boolean(this.anyToolNeedsUpdate);
        const hasUpd = hasGhUpd || hasWrkOrToolUpd;
        const isPausedOrWaitingDisk = Boolean(this.state.maintenance_mode) || !this.isClusterIntakeActive || this.allActiveFrozen || (this.totalWaitingDiskCount > 0) || (this.totalActiveCount === 0 && this.totalPausedCount > 0);

        const isIdleClean = (totalRemaining === 0 && !hasErr && !isPausedOrWaitingDisk);
        let bodyHex = '#0284c7';
        let rimHex = '#38bdf8';
        let mode = 'idle';

        if (!isIdleClean) {
          if (hasErr) {
            bodyHex = '#ef4444';
            rimHex = '#dc2626';
          } else if (isPausedOrWaitingDisk) {
            bodyHex = '#f59e0b';
            rimHex = '#fbbf24';
          } else {
            bodyHex = '#10b981';
            rimHex = '#34d399';
          }
          if (totalRemaining <= 0) {
            mode = hasErr ? 'err' : 'idle';
          } else if (totalRemaining <= 9) {
            mode = 'd1';
          } else if (totalRemaining <= 99) {
            mode = 'd2';
          } else {
            mode = 'inf';
          }
        }

        // Aktualizace (Manageru, workerů i nástrojů) = vždy fialový okraj
        const strokeHex = hasErr ? '#fecaca' : (hasUpd ? '#a78bfa' : rimHex);
        const favKey = `svg_v4l_${bodyHex}_${strokeHex}_${mode}_${totalRemaining > 99 ? 'inf' : totalRemaining}`;
        if (this._lastFaviconKey === favKey) return;
        this._lastFaviconKey = favKey;

        document.querySelectorAll('link[rel*="icon"]:not(#hb-favicon)').forEach(n => n.remove());
        let el = document.getElementById('hb-favicon');
        if (!el) {
          el = document.createElement('link');
          el.id = 'hb-favicon';
          el.rel = 'icon';
          document.head.appendChild(el);
        }

        const boxSvg = `<rect x="13" y="13" width="230" height="230" rx="46" fill="${bodyHex}" stroke="${strokeHex}" stroke-width="26"/>`;

        let inner = '';
        if (mode === 'idle') {
          const checkPath = 'M68 132 L110 174 L190 86';
          inner =
            `<path d="${checkPath}" fill="none" stroke="rgba(0,0,0,0.28)" stroke-width="38" stroke-linecap="round" stroke-linejoin="round"/>` +
            `<path d="${checkPath}" fill="none" stroke="#ffffff" stroke-width="28" stroke-linecap="round" stroke-linejoin="round"/>`;
        } else if (mode === 'inf') {
          const inf = favLemniscatePath(128, 128, 76, 40);
          inner =
            `<path d="${inf}" fill="none" stroke="rgba(0,0,0,0.38)" stroke-width="36" stroke-linejoin="round"/>` +
            `<path d="${inf}" fill="none" stroke="#ffffff" stroke-width="26" stroke-linejoin="round"/>`;
        } else if (mode === 'd1') {
          inner = favGlyphRow(String(totalRemaining), 162, 26, 0, '#ffffff', 1.08);
        } else if (mode === 'd2') {
          inner = favGlyphRow(String(totalRemaining), 130, 22, 8, '#ffffff', 1.0);
        } else {
          inner = favGlyphRow('!', 160, 28, 0, '#ffffff', 1.0);
        }

        const svgStr = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">${boxSvg}${inner}</svg>`;
        el.type = 'image/svg+xml';
        el.href = 'data:image/svg+xml;utf8,' + encodeURIComponent(svgStr);
      } catch (e) {}
    },
    async saveLanguagePref() {
      this.langLockUntil = Date.now() + 3000;
      localStorage.setItem('hb_ui_lang', this.uiLang);
      document.documentElement.setAttribute('lang', this.uiLang);
      if (this.state && this.state.settings) {
        this.state.settings.ui_lang = this.uiLang;
      }
      await this.saveGlobalSettings();
    },
    resetFilterPages() {
      this.queuePage = 1;
      this.historyPage = 1;
    },
    matchesJobUnifiedFilters(j) {
      if (!j) return false;
      if (this.filterPreset && j.preset_name !== this.filterPreset) return false;
      if (this.filterRes && `${j.res_in} → ${j.res_out}` !== this.filterRes) return false;
      if (this.filterWorker && j.worker_name !== this.filterWorker) return false;
      if (this.filterPremux === 'OK' && !(j.premux_status === 'OK' || j.premux_applied)) return false;
      if (this.filterEncDev && !this.jobMatchesEncDev(j, this.filterEncDev)) return false;
      if (this.filterPremux === 'FALLBACK' && !(j.premux_status === 'FALLBACK' || (j.is_disc_source && !j.premux_applied && j.premux_status !== 'OK'))) return false;
      if (this.filterNetFallback && !j.is_net_fallback) return false;
      if (this.filterIneffective && !j.is_ineffective) return false;
      if (this.filterVersion && this.searchInCompleted) {
        const v = this.extractJobWorkerVersion(j);
        if (v !== this.filterVersion) return false;
      }
      const q = (this.searchQuery || '').toLowerCase().trim();
      if (/^#\d+$/.test(q)) return String(j.id) === q.slice(1);     // „#123“ = přesně úloha 123 (P1)
      if (q) {
        const v = this.extractJobWorkerVersion(j);
        const m1 = j.original_filename && j.original_filename.toLowerCase().includes(q);
        const m2 = j.dest_filename && j.dest_filename.toLowerCase().includes(q);
        const m3 = j.worker_name && j.worker_name.toLowerCase().includes(q);
        const m4 = String(j.id).includes(q);
        const m5 = j.status && j.status.toLowerCase().includes(q);
        const m6 = j.preset_name && j.preset_name.toLowerCase().includes(q);
        const m7 = (j.source_path && j.source_path.toLowerCase().includes(q)) || (j.dest_path && j.dest_path.toLowerCase().includes(q));
        const m8 = v && v.toLowerCase().includes(q);
        if (!m1 && !m2 && !m3 && !m4 && !m5 && !m6 && !m7 && !m8) return false;
      }
      return true;
    },
    pruneUnavailableFilters() {
      const st = this.unifiedFilterStats;
      if (this.filterRes && !st.resMap[this.filterRes]) this.filterRes = '';
      if (this.filterPremux === 'OK' && st.premuxOk <= 0) this.filterPremux = '';
      if (this.filterPremux === 'FALLBACK' && st.premuxFb <= 0) this.filterPremux = '';
      if (this.filterEncDev && !(st.encMap[this.filterEncDev] > 0)) this.filterEncDev = '';
      if (this.filterNetFallback && st.netFallback <= 0) this.filterNetFallback = false;
      if (this.filterIneffective && st.ineffective <= 0) this.filterIneffective = false;
      if (this.filterPreset && !st.presets.includes(this.filterPreset)) this.filterPreset = '';
      if (this.filterWorker && !st.workers.includes(this.filterWorker)) this.filterWorker = '';
      if (this.filterVersion && (!this.searchInCompleted || !st.versions.includes(this.filterVersion))) this.filterVersion = '';
    },
    focusUnifiedSearch() {
      this.$nextTick(() => {
        const el = this.$refs.unifiedSearchInput;
        if (el && typeof el.focus === 'function') {
          el.focus();
          if (typeof el.select === 'function' && this.searchQuery) el.select();
        }
      });
    },
    toggleQueueFilters(forceOpen = null) {
      const nextOpen = (forceOpen === null) ? !this.queueFiltersExpanded : Boolean(forceOpen);
      this.queueFiltersExpanded = nextOpen;
      if (nextOpen) {
        if (forceOpen === null) {
          this.searchInQueue = true;
          this.searchInCompleted = false;
          this.$nextTick(() => this.pruneUnavailableFilters());
        }
        this.focusUnifiedSearch();
      }
    },
    openGlobalSearch() {
      this.switchTab('search');
    },
    toggleMonTools() {
      this.monToolsUserToggled = !this.monToolsOpen;
    },
    toggleSecNet() {
      this.secNetUserToggled = !this.secNetExpanded;
    },
    onGlobalKeyDown(ev) {
      if (!ev) return;
      if (this.sample.open) { if (ev.key === 'Escape') { ev.preventDefault(); this.sampleClose(); } return; }      // ukázka je nad editorem
      if (this.sizeW.open) { if (ev.key === 'Escape') { ev.preventDefault(); this.sizeClose(); } return; }
      if (this.ed?.open && this.ed.fr.full) { this.edFullKey(ev); return; }
      const ae = document.activeElement;
      const isEditable = ae && (['INPUT', 'TEXTAREA', 'SELECT'].includes(ae.tagName) || ae.isContentEditable);
      if (ev.key === 'Escape') {
        if (this.ed?.save?.open) { ev.preventDefault(); this.ed.save.open = false; return; }
        if (this.ed?.closeAsk) { ev.preventDefault(); this.ed.closeAsk = false; return; }   // dotaz při zavření → Zpět
        if (this.ed?.open && this.ed.af >= 0) { ev.preventDefault(); this.ed.af = -1; return; }   // zvukové filtry stopy (2.17.0-dev.2)
        if (this.ed?.open) { ev.preventDefault(); this.edClose(); return; }
        // okna z 2.16.0-dev.17 (Upravit vybrané, Převést znovu, okno presetu) – Esc dřív nezavíral
        if (this.me?.open) { ev.preventDefault(); this.meClose(); return; }
        if (this.again?.open) { ev.preventDefault(); this.againClose(); return; }
        if (this.ppx?.open) { ev.preventDefault(); this.ppx.open = false; return; }
        if (this.pp?.open) { ev.preventDefault(); this.pp.open = false; return; }
        if (this.prepPicker?.open) { ev.preventDefault(); this.prepPicker.open = false; return; }
        if (this.prepDetail?.open) { ev.preventDefault(); this.prepDetail.open = false; return; }
        if (this.showOnboardingModal) { return; } // Průvodce je chráněn proti nechtěnému zavření klávesou Escape
        if (this.smbModal?.open) { ev.preventDefault(); this.smbModal.open = false; this.confirmingClearSmb = false; return; }
        if (this.addWorkerModal?.open) { ev.preventDefault(); this.addWorkerModal.open = false; return; }
        if (this.dupModal?.open) { ev.preventDefault(); this.dupModal.open = false; return; }
        if (this.delWorkerModal?.open) { ev.preventDefault(); this.delWorkerModal.open = false; return; }
        if (this.inspectModal?.open) { ev.preventDefault(); this.inspectModal.open = false; return; }
        if (this.place.id) { ev.preventDefault(); this.placeClose(); return; }
        if (this.moreActionsOpen) { ev.preventDefault(); this.closeMoreActions(); return; }
        if (this.prepSortOpen) { ev.preventDefault(); this.prepSortOpen = false; return; }
        if (this.prepCleanOpen) { ev.preventDefault(); this.prepCleanClose(); return; }
        if (this.mobileMoreOpen) { ev.preventDefault(); this.mobileMoreOpen = false; return; }
        if (this.isSearchPanelOpen && ae === this.$refs.unifiedSearchInput) {
          if ((this.searchQuery || '').trim()) {
            this.searchQuery = '';
            this.resetFilterPages();
          } else {
            ae.blur();
          }
        }
        return;
      }
      if (ev.key === '/' && !ev.ctrlKey && !ev.metaKey && !ev.altKey && !isEditable) {
        ev.preventDefault();
        this.openGlobalSearch();
      }
    },
    onUnifiedSearchInput() {
      this.resetFilterPages();
      if (this.searchInCompleted && this.histPart()) this.fetchHistory();
    },
    // 4K úloha, kterou žádný worker nevezme (žádný povolený worker se 4K a aspoň 4 sloty) – P2
    async loadDbBackups() {
      const r = await this.apiFetch('/api/v2/backups');
      if (r.ok) { const d = await r.json().catch(() => ({})); this.dbBackups = Array.isArray(d.backups) ? d.backups : []; }
    },
    job4kNobody(job) {
      // Jen úlohy pro procesor – „Rozlišení“ a 4K pravidlo workeru platí jen pro procesor (2.14); úloha pro grafiku má štítek „Není worker pro …“
      return !!job && job.status === 'WAITING' && job.res_out === '4K' && !HB_GPU_DEVICES.includes(job.enc_device) && this.state.queue_4k_unservable === true;
    },
    workerCooldownMin(w) {
      const s = Number(w?.cooldown_left_s || 0);
      return s > 0 ? Math.max(1, Math.ceil(s / 60)) : 0;
    },
    workerBoundElsewhere(w) {
      return this.wkBoundElsewhere.some(b => b.name === w?.worker_name);
    },
    ico(name, sizeCls = 'w-4 h-4', sw = 2) {
      const inner = SVG_ICONS[name] || SVG_ICONS['info'];
      return `<svg class="${sizeCls}" fill="none" stroke="currentColor" stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round" viewBox="0 0 24 24" aria-hidden="true">${inner}</svg>`;
    },
    hasValidInputBitrate(j) {
      const v = Number(j?.v_bitrate_in_kbps || 0);
      return v > 0 && v !== 2500;
    },
    isChangelogOpen(idx) {
      return Boolean(this.changelogOpenMap[idx]);
    },
    toggleChangelogSection(idx) {
      this.changelogOpenMap[idx] = !this.changelogOpenMap[idx];
    },
    expandAllChangelog(openAll) {
      const nextMap = {};
      this.parsedChangelogSections.forEach((_, idx) => {
        nextMap[idx] = openAll ? true : (idx < 2);
      });
      this.changelogOpenMap = nextMap;
    },
    toggleGuiPref(key) {
      this[key] = !this[key];
      if (key === 'showQueueEta') this.saveQueueEtaSetting();
      else if (key === 'enablePagination') this.togglePaginationSetting();
      else if (key === 'requireTwoClickConfirm') this.saveClickConfirmSetting();
    },
    hasFilesInDragEvent(ev) {
      if (!ev || !ev.dataTransfer) return false;
      const types = Array.from(ev.dataTransfer.types || []);
      return types.includes('Files') || types.includes('application/x-moz-file');
    },
    onWindowDragEnter(ev) {
      if (this.hasFilesInDragEvent(ev)) {
        ev.preventDefault();
        ev.stopPropagation();
        this.dragDepth++;
        this.isFileDragging = true;
      }
    },
    onWindowDragOver(ev) {
      if (this.hasFilesInDragEvent(ev)) {
        ev.preventDefault();
        ev.stopPropagation();
        ev.dataTransfer.dropEffect = 'copy';
        this.isFileDragging = true;
      }
    },
    onWindowDragLeave(ev) {
      if (this.hasFilesInDragEvent(ev)) {
        ev.preventDefault();
        ev.stopPropagation();
        this.dragDepth = Math.max(0, this.dragDepth - 1);
        if (this.dragDepth === 0) this.isFileDragging = false;
      }
    },
    async onWindowDrop(ev) {
      if (!this.hasFilesInDragEvent(ev)) return;
      ev.preventDefault();
      ev.stopPropagation();
      this.dragDepth = 0;
      this.isFileDragging = false;
      const files = ev.dataTransfer?.files;
      if (!files || !files.length) return;
      await this.importQueueFiles(Array.from(files));
    },
    // Import jednoho i více .json souborů (výběr v dialogu i přetažení na stránku); u více souborů jedno souhrnné hlášení.
    async importQueueFiles(fileList) {
      const files = Array.from(fileList || []);
      const jsons = files.filter(f => f.name.toLowerCase().endsWith('.json'));
      files.filter(f => !f.name.toLowerCase().endsWith('.json')).forEach(f => this.toast(this.t('toast_not_json_fmt', f.name), 'warn'));
      if (!jsons.length) return;
      if (jsons.length === 1) { await this.importQueueFileObj(jsons[0]); return; }
      let added = 0, skipped = 0, failed = 0;
      for (const f of jsons) {
        const res = await this.importQueueFileObj(f, true);
        if (res.ok) { added += res.added; skipped += res.skipped; } else { failed += 1; }
      }
      this.toast(this.t('toast_import_multi_fmt', jsons.length, added, skipped, failed), failed > 0 ? 'warn' : 'success');
      this.switchTab('queue'); this.fetchState(true);
    },
    async importQueueFileObj(file, silent = false) {
      const fd = new FormData(); fd.append('file', file);
      const r = await this.apiFetch('/api/v2/jobs/import', { method: 'POST', body: fd }, 0);
      if (r.ok) {
        const d = await r.json();
        if (!silent) {
          this.toast(this.t('toast_import_ok_fmt', file.name, d.added, d.skipped));
          this.switchTab('queue'); this.fetchState(true);
        }
        return { ok: true, added: Number(d.added || 0), skipped: Number(d.skipped || 0) };
      }
      if (!silent) this.toast(this.t('toast_import_err_fmt', file.name), 'error');
      return { ok: false, added: 0, skipped: 0 };
    },
    // Klik na verzi v hlavičce -> historie změn v Nastavení (samostatná záložka zrušena)
    openChangelog() {
      this.switchTab('settings', 'changelog');
    },
    markChangelogSeen() {
      const v = this.state?.manager_version || '';
      if (!v) return;
      this.changelogSeenVersion = v;
      this.saveUiPref('changelog_seen', v);
    },
    async triggerStopAllWorkers() {
      if (this.requireTwoClickConfirm && !this.confirmingStopAll) {
        this.confirmingStopAll = true;
        setTimeout(() => { this.confirmingStopAll = false; }, 4000);
        return;
      }
      this.confirmingStopAll = false;
      const r = await this.apiFetch('/api/v2/cluster/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'stop_all_active' }) });
      if (r && r.ok) {
        this.toast(this.t('toast_all_workers_stopped'), 'warn');
      } else {
        this.toast(this.t('toast_action_failed'), 'error');
      }
      this.fetchState(true);
    },
    async triggerStopWorker(w) {
      const name = w.worker_name;
      if (this.requireTwoClickConfirm && !this.confirmingWorkerStop[name]) {
        this.confirmingWorkerStop[name] = true;
        setTimeout(() => { delete this.confirmingWorkerStop[name]; }, 4000);
        return;
      }
      delete this.confirmingWorkerStop[name];
      const r = await this.apiFetch(`/api/v2/workers/${encodeURIComponent(name)}/stop`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ disable_worker: true }) });
      if (r.ok) {
        const d = await r.json();
        this.toast(this.t('toast_worker_stopped_fmt', name, d.stopped_jobs || 0), 'warn');
        this.fetchState(true);
      }
    },
    triggerRemoveWorker(w) {
      if (w.active_jobs_count > 0 || w.held_disk_jobs_count > 0) {
        this.toast(this.t('wrk_locked_trash_tip'), 'warn');
        return;
      }
      // 2.15.0-dev.15: místo dvojkliku potvrzení s volbami – Zrušit i schválení (jen se zapnutým schvalováním, výchozí zapnuto)
      // a Smazat i historii převodů ve Statistikách (výchozí vypnuto, nevratné). Tlačítko říká, co přesně smaže.
      const name = w.worker_name;
      this.delWorkerModal = {
        open: true, name, approval: Boolean(this.secWk.approval), revoke: true, history: false,
        statsCount: Number(this.state.analytics?.per_worker?.[name]?.count || 0), busy: false, armed: false,
      };
    },
    delWorkerConfirmLabel() {
      const m = this.delWorkerModal;
      if (m.armed) return this.t('wrk_delete_confirm');
      const rv = m.approval && m.revoke;
      return this.t(rv && m.history ? 'wrk_del_btn_all' : rv ? 'wrk_del_btn_revoke' : m.history ? 'wrk_del_btn_history' : 'wrk_del_btn_plain');
    },
    delWorkerDisarm() {
      // změna voleb: potvrzuje se znovu to, co je teď vidět na tlačítku
      this.delWorkerModal.armed = false;
      clearTimeout(this._delWorkerArmTimer);
    },
    async confirmRemoveWorker() {
      const m = this.delWorkerModal;
      if (!m.open || m.busy) return;
      // 2.16.0-dev.2: dvojí potvrzení jako u ostatních nevratných akcí (Nastavení → Potvrzovat dvojím kliknutím)
      if (this.requireTwoClickConfirm && !m.armed) {
        m.armed = true;
        clearTimeout(this._delWorkerArmTimer);
        this._delWorkerArmTimer = setTimeout(() => { m.armed = false; }, 4000);
        return;
      }
      m.armed = false;
      clearTimeout(this._delWorkerArmTimer);
      m.busy = true;
      const q = new URLSearchParams();
      if (m.approval && m.revoke) q.set('revoke', '1');
      if (m.history) q.set('history', '1');
      const qs = q.toString();
      try {
        const r = await this.apiFetch(`/api/v2/workers/${encodeURIComponent(m.name)}${qs ? '?' + qs : ''}`, { method: 'DELETE' });
        if (r.ok) {
          const d = await r.json().catch(() => ({}));
          const msg = [this.t('toast_worker_deleted_fmt', m.name)];
          if (d.revoked) msg.push(this.t('toast_worker_del_revoked'));
          if (d.history) msg.push(this.t('toast_worker_del_history_fmt', d.history.deleted_jobs || 0));
          this.toast(msg.join(' '));
          m.open = false;
          this.fetchState(true);
        } else {
          const err = await r.json().catch(() => ({}));
          this.toast(err.detail || 'Cannot delete worker!', 'error');
        }
      } finally {
        m.busy = false;
      }
    },
    isWorkerPremuxReady(w) {
      if (!w || !w.use_local_temp) return false;
      if (w.premux_capable !== undefined) return Boolean(w.premux_capable);
      return Boolean(w.telemetry?.diag?.mkvmerge_ok);
    },
    toolDisplayLabel(k) {
      const m = { hbcli: 'HBCLI', ffmpeg: 'FFMPEG', ffprobe: 'FFPROBE', mkvpropedit: 'MKVPROPEDIT', mkvmerge: 'MKVMERGE', '7z': '7-ZIP' };
      return m[k] || k.toUpperCase();
    },
    toolTooltipLabel(k) {
      const m = { hbcli: 'HandBrakeCLI', ffmpeg: 'FFmpeg', ffprobe: 'FFprobe', mkvpropedit: 'MKVpropedit', mkvmerge: 'MKVmerge', '7z': '7-Zip' };
      return m[k] || String(k || '').toUpperCase();
    },
    getWorkerOsKey(w) {
      const s = String(w?.telemetry?.diag?.os || '').toLowerCase();
      // Sada centrálních nástrojů podle architektury: „linux“ = x86-64, „linux_arm64“ = ARM; jiná architektura sadu nemá
      if (s.includes('linux')) return ({ amd64: 'linux', arm64: 'linux_arm64' })[this.workerArch(w)] || '';
      return s.includes('win') ? 'windows' : '';
    },
    isWorkerToolPendingSync(w, toolKey) {
      if (!w || !w.is_online || !w.telemetry?.diag) return false;
      const osKey = this.getWorkerOsKey(w);
      if (!osKey) return false;
      const central = this.state.binaries?.[osKey]?.[toolKey];
      if (!central || !central.available || !central.md5) return false;
      const d = w.telemetry.diag;
      const map = { hbcli: d.hb_md5, ffmpeg: d.ffmpeg_md5, ffprobe: d.ffprobe_md5, mkvpropedit: d.mkvpropedit_md5, mkvmerge: d.mkvmerge_md5, '7z': d.sevenzip_md5 };
      if (map[toolKey]) return map[toolKey] !== central.md5;
      return false;
    },
    workerPendingBinaries(w) {
      return ['hbcli', 'ffmpeg', 'ffprobe', 'mkvpropedit', 'mkvmerge', '7z'].filter(k => this.isWorkerToolPendingSync(w, k)).map(k => this.toolDisplayLabel(k));
    },
    workerPendingToolNames(w) {
      return ['hbcli', 'ffmpeg', 'ffprobe', 'mkvpropedit', 'mkvmerge', '7z'].filter(k => this.isWorkerToolPendingSync(w, k)).map(k => this.toolTooltipLabel(k));
    },
    // Worker nemá nástroje, ale brzy je mít bude: Manager sadu stahuje, nebo ji pro platformu workeru má a worker si ji
    // stahuje (Manager to hlásí v tools_syncing, nejdéle 10 min). Není to chyba – červeně jen chyby (2.15).
    workerToolsComing(w) {
      return Boolean(this.toolsetDownloading || w?.tools_syncing);
    },
    // Štítek „! Pre-Mux“ (bublina v hlavičce, postranní panel): Smart Pre-Mux zapnutý a worker ho neumí. Ne když nástroje
    // chybějí nebo se stahují – Pre-Mux nejde právě kvůli nim, to říká štítek „! Tools“ / „⬇ Tools“.
    workerShowsPremuxChip(w) {
      return Boolean(this.state?.settings?.smart_premux) && !this.isWorkerPremuxReady(w) && !this.workerToolsComing(w)
        && this.workerMissingTools(w).length === 0;
    },
    workerMissingTools(w) {
      const d = w?.telemetry?.diag;
      if (!d) return [];
      const arr = [];
      if (!d.hb_version || d.hb_version === 'CHYBÍ' || d.hb_version === 'MISSING') arr.push('HBCLI');
      if (!d.ffmpeg_ok || !d.ffprobe_ok) arr.push('FFmpeg');
      if (!d.mkvmerge_ok || !d.mkvpropedit_ok) arr.push('MKVToolNix');
      if (d.sevenzip_ok === false) arr.push('7-Zip');
      return arr;
    },
    getWorkerToolBadges(w) {
      const d = w?.telemetry?.diag || {};
      const osKey = this.getWorkerOsKey(w);
      const bins = (this.state.binaries && osKey) ? (this.state.binaries[osKey] || {}) : {};
      const bld = this.workerToolsComing(w);   // Manager sadu stahuje / worker si ji stahuje → chybějící nástroj brzy dorazí
      const items = [];

      const hbC = bins.hbcli || {};
      const hbPend = this.isWorkerToolPendingSync(w, 'hbcli');
      const hbMiss = !d.hb_version || d.hb_version === 'CHYBÍ' || d.hb_version === 'MISSING';
      const hbSync = Boolean(hbC.md5 && d.hb_md5 && hbC.md5 === d.hb_md5);
      items.push({
        key: 'hbcli',
        label: hbMiss ? (bld ? '⬇ HBCLI: Download...' : '! HBCLI: MISSING') : (hbPend ? 'HBCLI: Sync...' : `HBCLI: v${String(d.hb_version).replace(/^v/, '')}${hbSync ? ' ✓' : ''}`),
        cls: hbMiss ? (bld ? 'bg-sky-950 border-sky-400 text-sky-200 hb-sync-pulse' : 'bg-rose-950 border-rose-500 text-rose-200 hb-sync-pulse') : (hbPend ? 'bg-sky-950 border-sky-500 text-sky-200 hb-sync-pulse' : 'bg-emerald-950 border-emerald-800 text-emerald-300'),
        tooltip: `HandBrakeCLI ${hbMiss ? 'MISSING' : ('v' + String(d.hb_version).replace(/^v/, ''))} | x265 ${d.x265_version || '?'}\nMD5: ${d.hb_md5 || 'N/A'}`
      });

      const ffC = bins.ffmpeg || {};
      const ffPend = this.isWorkerToolPendingSync(w, 'ffmpeg') || this.isWorkerToolPendingSync(w, 'ffprobe');
      const ffMiss = !d.ffmpeg_ok || !d.ffprobe_ok;
      const ffSync = Boolean(ffC.md5 && d.ffmpeg_md5 && ffC.md5 === d.ffmpeg_md5);
      const ffVer = String(ffC.version || d.ffmpeg_version || 'OK').replace(/^v/, '');
      items.push({
        key: 'ffmpeg',
        label: ffMiss ? (bld ? '⬇ FFmpeg: Download...' : '! FFmpeg: MISSING') : (ffPend ? 'FFmpeg: Sync...' : `FFmpeg: v${ffVer}${ffSync ? ' ✓' : ''}`),
        cls: ffMiss ? (bld ? 'bg-sky-950 border-sky-400 text-sky-200 hb-sync-pulse' : 'bg-rose-950 border-rose-500 text-rose-200 hb-sync-pulse') : (ffPend ? 'bg-sky-950 border-sky-500 text-sky-200 hb-sync-pulse' : 'bg-emerald-950 border-emerald-800 text-emerald-300'),
        tooltip: `FFmpeg + FFprobe (v${ffVer})\nMD5: ${d.ffmpeg_md5 || 'N/A'}`
      });

      const mkvC = bins.mkvmerge || {};
      const mkvPend = this.isWorkerToolPendingSync(w, 'mkvmerge') || this.isWorkerToolPendingSync(w, 'mkvpropedit');
      const mkvMiss = !d.mkvmerge_ok || !d.mkvpropedit_ok;
      const mkvSync = Boolean(mkvC.md5 && d.mkvmerge_md5 && mkvC.md5 === d.mkvmerge_md5);
      const mkvVer = String(d.mkv_version || mkvC.version || 'OK').replace(/^v/, '');
      items.push({
        key: 'mkv',
        label: mkvMiss ? (bld ? '⬇ MKVToolNix: Download...' : '! MKVToolNix: MISSING') : (mkvPend ? 'MKVToolNix: Sync...' : `MKVToolNix: v${mkvVer}${mkvSync ? ' ✓' : ''}`),
        cls: mkvMiss ? (bld ? 'bg-sky-950 border-sky-400 text-sky-200 hb-sync-pulse' : 'bg-rose-950 border-rose-500 text-rose-200 hb-sync-pulse') : (mkvPend ? 'bg-sky-950 border-sky-500 text-sky-200 hb-sync-pulse' : 'bg-emerald-950 border-emerald-800 text-emerald-300'),
        tooltip: `MKVToolNix v${mkvVer}\nMD5: ${d.mkvmerge_md5 || 'N/A'}`
      });

      const szC = bins['7z'] || {};
      const szPend = this.isWorkerToolPendingSync(w, '7z');
      const szMiss = d.sevenzip_ok === false;
      const szSync = Boolean(szC.md5 && d.sevenzip_md5 && szC.md5 === d.sevenzip_md5);
      const szVer = String((d.sevenzip_version && d.sevenzip_version !== 'OK') ? d.sevenzip_version : (szC.version || '26.06')).replace(/^v/, '');
      items.push({
        key: '7z',
        label: szMiss ? (bld ? '⬇ 7-Zip: Download...' : '! 7-Zip: MISSING') : (szPend ? '7-Zip: Sync...' : `7-Zip: v${szVer}${szSync ? ' ✓' : ''}`),
        cls: szMiss ? (bld ? 'bg-sky-950 border-sky-400 text-sky-200 hb-sync-pulse' : 'bg-rose-950 border-rose-500 text-rose-200 hb-sync-pulse') : (szPend ? 'bg-sky-950 border-sky-500 text-sky-200 hb-sync-pulse' : 'bg-emerald-950 border-emerald-800 text-emerald-300'),
        tooltip: `7-Zip v${szVer} (.ISO UDF support)\nMD5: ${d.sevenzip_md5 || 'N/A'}`
      });

      return items;
    },
    getBinaryBarBadge(osKey, toolKey) {
      const c = this.state.binaries?.[osKey]?.[toolKey];
      const pend = this.onlineWorkers.filter(w => this.getWorkerOsKey(w) === osKey && this.isWorkerToolPendingSync(w, toolKey));
      if (c && c.updating) {
        return { cls: 'bg-sky-950 border-sky-400 text-sky-200 font-bold hb-sync-pulse', text: '⬇ ' + this.t('ts_pl_downloading'), tooltip: this.t('ts_bar_downloading_tip') };
      }
      if (c && c.available) {
        const mb = (c.size / 1048576).toFixed(1) + ' MB';
        const curVer = c.version ? String(c.version).replace(/^v/, '') : '';
        const v = curVer ? `v${curVer} ` : '';
        const tip = `${c.set ? this.t('ts_bar_set_tip', c.set) + '\n' : ''}File: ${c.filename}\nMD5: ${c.md5}`;
        if (pend.length > 0) {
          return {
            cls: 'bg-sky-950 border-sky-500 text-sky-200 hb-sync-pulse',
            text: `${v}(${mb}) -> Sync (${pend.length})`,
            tooltip: `Waiting sync to: ${pend.map(x => x.worker_name).join(', ')}`
          };
        }
        if (!c.set) {
          return { cls: 'bg-amber-950/90 border-amber-500 text-amber-200', text: `${v || '? '}(${mb})`, tooltip: this.t('ts_pl_unknown_tip') + '\n' + tip };
        }
        return { cls: 'bg-emerald-950 border-emerald-700 text-emerald-300 hover:border-emerald-500', text: `${v || 'OK '}(${mb})`, tooltip: tip };
      }
      return { cls: 'bg-rose-950 border-rose-600 text-rose-200 font-bold hb-sync-pulse', text: '! MISSING', tooltip: `Missing in /data/binaries/${osKey}/` };
    },
    // Sada nástrojů (2.15): Manager stahuje hotové nástroje z vydání tools-… na GitHubu
    // „Čeká na nástroje“ u workeru (2.15): na kterou sadu čeká, nebo že pro jeho platformu sada není
    workerWaitsToolsTip(w) {
      if (!w?.tools_platform) return this.t('w_waits_tools_tip_none');
      return this.t('w_waits_tools_tip', this.toolsetPlatformLabel(w.tools_platform));
    },
    // Monitoring: platformu ukázat, když ji cluster potřebuje nebo pro ni Manager má sadu; zbylé soubory bez sady, které
    // nikdo nepoužívá, ne (2.17.0-dev.12)
    toolsetPlatformShown(p) {
      const pl = (this.state.toolset?.platforms || {})[p] || {};
      return Boolean(pl.needed || (pl.set && this.state.binaries?.[p]?.hbcli?.available));
    },
    toolsetPlatformLabel(p) {
      return ({ linux: 'Linux x86-64', linux_arm64: 'Linux ARM64', windows: 'Windows x64' })[p] || String(p || '?');
    },
    toolsetVersionsText(m) {
      const v = (m && m.versions) || {};
      if (!v.handbrake) return '';
      return `HandBrake ${v.handbrake} · FFmpeg ${v.ffmpeg} · MKVToolNix ${v.mkvtoolnix} · 7-Zip ${v['7zip']}`;
    },
    toolsetSourceLabel() {
      const ts = this.state.toolset || {};
      if (!ts.active) return '';
      if (ts.active.unverified) return this.t('ts_src_unverified');
      return this.t({ github: 'ts_src_github', image: 'ts_src_image', upload: 'ts_src_upload' }[ts.source] || 'ts_src_github');
    },
    toolsetPlatformBadge(p) {
      const pl = (this.state.toolset?.platforms || {})[p] || {};
      // Platforma, kterou žádný stroj clusteru nepoužívá: žádné varování o souborech, které tam zbyly z dřívějška (2.17.0-dev.12)
      if (!pl.needed && ['unknown_origin', 'other_set', 'damaged'].includes(pl.state)) return { cls: 'bg-slate-900 border-slate-700 text-slate-400', text: this.t('ts_pl_not_needed') };
      switch (pl.state) {
        case 'ok': return { cls: 'bg-emerald-950 border-emerald-700 text-emerald-300', text: this.t('ts_pl_ok') };
        case 'downloading': return { cls: 'bg-sky-950 border-sky-400 text-sky-200 hb-sync-pulse', text: `${this.t('ts_pl_downloading')} ${this.toolsetProgressPct} %` };
        case 'installing': return { cls: 'bg-sky-950 border-sky-400 text-sky-200 hb-sync-pulse', text: this.t('ts_pl_installing') };
        case 'other_set': return { cls: 'bg-amber-950 border-amber-500 text-amber-200', text: this.t('ts_pl_other_set', pl.set) };
        case 'unknown_origin': return { cls: 'bg-amber-950 border-amber-500 text-amber-200', text: this.t('ts_pl_unknown') };
        case 'damaged': return { cls: 'bg-rose-950 border-rose-600 text-rose-200 hb-sync-pulse', text: this.t('ts_pl_damaged') };
        default:
          return pl.needed
            ? { cls: 'bg-rose-950 border-rose-600 text-rose-200 hb-sync-pulse', text: this.t('ts_pl_missing') }
            : { cls: 'bg-slate-900 border-slate-700 text-slate-400', text: this.t('ts_pl_not_needed') };
      }
    },
    applyToolsetPayload(d) {
      if (!d || !d.toolset) return;
      this.state.toolset = Object.assign({}, d.toolset, { missing_binaries: d.missing_binaries || [] });
      if (d.binaries) this.state.binaries = d.binaries;
    },
    async toolsetAction(path, okKey) {
      const r = await this.apiFetch(`/api/v2/toolset/${path}`, { method: 'POST' });
      const d = await r.json().catch(() => ({}));
      if (r.ok) {
        this.applyToolsetPayload(d);
        if (okKey) this.toast(this.t(okKey));
      } else {
        this.toast(d.detail || this.t('toast_action_failed'), 'error');
      }
      return r.ok;
    },
    toolsetCheck() { return this.toolsetAction('check', 'toast_ts_checking'); },
    toolsetSwitch() { return this.toolsetAction('switch', 'toast_ts_switching'); },
    toolsetUnpin() { return this.toolsetAction('unpin', 'toast_ts_unpinned'); },
    toolsetRetry() { return this.toolsetAction('retry', 'toast_ts_retrying'); },
    async toolsetReinstall() {
      if (this.toolsetDownloading) return;
      if (this.requireTwoClickConfirm && !this.confirmingForceReinstall) {
        this.confirmingForceReinstall = true;
        if (this._forceReinstallTimer) clearTimeout(this._forceReinstallTimer);
        this._forceReinstallTimer = setTimeout(() => { this.confirmingForceReinstall = false; }, 4500);
        return;
      }
      this.confirmingForceReinstall = false;
      if (this._forceReinstallTimer) { clearTimeout(this._forceReinstallTimer); this._forceReinstallTimer = null; }
      return this.toolsetAction('reinstall', 'toast_ts_reinstalling');
    },
    // Jak se worker dostane ke zdrojům a výsledkům: přímo na NAS, přes Manager (složky nemá zadané, nebo je nevidí – pak
    // oranžově, 2.16.0-dev.21), nebo vůbec (starší worker, nebo složku nevidí ani Manager)
    workerRelayTip(w) {
      return this.t(w?.storage_lost ? 'wrk_storage_lost_' + w.storage_lost : 'wrk_bubble_relay');
    },
    workerStorageChip(w) {
      if (w?.storage === 'wait') {
        return { text: this.t('mon_storage_wait'), tip: this.t('wrk_storage_wait_tip'), cls: 'bg-amber-950 border-amber-700 text-amber-300 cursor-help' };
      }
      if (w?.storage === 'relay') {
        return { text: this.t('mon_storage_relay'), tip: this.workerRelayTip(w),
                 cls: (w.storage_lost ? 'bg-amber-950 border-amber-700 text-amber-300' : 'bg-sky-950 border-sky-700 text-sky-300') + ' cursor-help' };
      }
      if (!w?.storage) return { text: this.t('mon_storage_unknown'), tip: '', cls: 'bg-slate-800 border-slate-700 text-slate-400' };
      return { text: 'R/W OK ✓', tip: '', cls: 'bg-emerald-950 border-emerald-700 text-emerald-300' };
    },
    needsWorkerUpdate(w) {
      const t = this.state.worker_target_version;
      return Boolean(t && w.version && w.version !== '?' && w.version !== t);
    },
    workerUpdateBadgeText(w) {
      return `v${w.version} → v${this.state.worker_target_version} ${this.workerUpdateBlockedUntil(w) ? '⏸' : '↑'}`;
    },
    workerUpdateBadgeTitle(w) {
      const tv = this.state.worker_target_version;
      const until = this.workerUpdateBlockedUntil(w);
      if (until) {
        const o = this.workerOta(w);
        return this.t('wrk_update_blocked_tip', o.target || tv, this.workerUpdateReasonText(o.reason) + (o.detail ? ` – ${o.detail}` : ''), this.formatEpoch(until));
      }
      return (w.active_jobs_count > 0) ? this.t('wrk_update_after_job_tip', tv) : this.t('wrk_update_pending_tip', tv);
    },
    // O4: stav aktualizace hlášený workerem (telemetrie diag.ota) – kanál a čekání po neúspěchu
    workerOta(w) {
      const o = w?.telemetry?.diag?.ota;
      return (o && typeof o === 'object') ? o : {};
    },
    workerChannelMismatch(w) {
      const wch = this.workerOta(w).channel;
      const mch = this.state.ghcr_images?.channel || this.state.github_updater?.channel;
      return Boolean(w?.is_windows === false && wch && mch && wch !== mch);
    },
    // Worker se má aktualizovat a není v čekání po neúspěchu: nic nového si nevezme, dokud nedokončí rozběhnuté
    // převody a neaktualizuje se (stejně jako mc.worker_waits_for_update v Manageru)
    workerWaitsForUpdate(w) {
      return this.needsWorkerUpdate(w) && !this.workerUpdateBlockedUntil(w);
    },
    workerUpdateBlockedUntil(w) {
      const until = Number(this.workerOta(w).blocked_until || 0);
      return (until * 1000 > Date.now()) ? until : 0;
    },
    workerUpdateReasonText(r) {
      const map = {
        rollback: 'wrk_upd_r_rollback', selftest_failed: 'wrk_upd_r_selftest', image_unchanged: 'wrk_upd_r_unchanged',
        helper_failed: 'wrk_upd_r_helper', pull_failed: 'wrk_upd_r_pull', download: 'wrk_upd_r_download',
        integrity: 'wrk_upd_r_integrity', no_docker_sock: 'wrk_upd_r_no_sock'
      };
      return map[r] ? this.t(map[r]) : (r || this.t('wrk_upd_r_error'));
    },
    managerUpdateFailure() {
      const f = this.state.github_updater?.failure;
      return (f && f.until && f.until * 1000 > Date.now()) ? f : null;
    },
    managerUpdateFailureText() {
      const f = this.managerUpdateFailure();
      if (!f) return '';
      const why = f.kind === 'rollback' ? (f.reason || '?') : (this.workerUpdateReasonText(f.kind) + (f.reason ? ` – ${f.reason}` : ''));
      return this.t(f.kind === 'rollback' ? 'set_ota_failure_rollback' : 'set_ota_failure_line', f.to || '?', why, this.formatEpoch(f.until));
    },
    async triggerWorkerUpdateNow(w) {
      const name = w.worker_name;
      if (this.requireTwoClickConfirm && !this.confirmingWorkerUpdate[name]) {
        this.confirmingWorkerUpdate[name] = true;
        setTimeout(() => { delete this.confirmingWorkerUpdate[name]; }, 4000);
        return;
      }
      delete this.confirmingWorkerUpdate[name];
      const r = await this.apiFetch(`/api/v2/workers/${encodeURIComponent(name)}/update_now`, { method: 'POST' });
      if (r.ok) {
        const d = await r.json().catch(() => ({}));
        this.toast(this.t(d.queued ? 'toast_update_now_sent' : 'toast_update_now_current', name), d.queued ? 'success' : 'warn');
      } else {
        this.toast(this.t('toast_update_failed'), 'error');
      }
    },
    // Úloha jen na část filmu (2.14): délka té části, celý film v popisku
    // Odhad převodu čekající úlohy (2.14, od 2.19.0-dev.3 ho i s workerem a začátkem počítá Manager)
    jobEtaInfo(job) {
      const p = job && job.status === 'WAITING' && this.showQueueEta ? job.pl : null;
      return p ? { sec: p.e - p.s, start: p.s - this.srvNow(), worker: p.w, eta: [p.e - p.s, p.o, p.n, p.b] } : null;
    },
    srvNow() { return Number(this.state.server_time || 0) || Math.floor(Date.now() / 1000); },
    // Čas v budoucnu: „22:32“, „zítra 0:42“, později „za 2 dny 5 h“; about = na půl hodiny („zítra kolem 1:00“). Přesný den a hodinu
    // píše dayText – zkratka dne („po 6:34“) se četla jako „až po“ (2.19.0-dev.4)
    whenText(ts, about = false) {
      const v = this.dayDiff(ts), hm = this.hmText(about ? Math.round(ts / 1800) * 1800 : ts), x = about ? this.t('sq_about', hm) : hm;
      return v <= 0 ? x : (v === 1 ? this.t('sq_day_tomorrow', x) : this.t('sq_in', this.daysText(ts - this.srvNow())));
    },
    dayDiff(ts) {
      const day = (x) => { const d = new Date(x * 1000); return new Date(d.getFullYear(), d.getMonth(), d.getDate()); };
      return Math.round((day(ts) - day(this.srvNow())) / 864e5);
    },
    hmText(ts) { const d = new Date(ts * 1000); return d.getHours() + ':' + String(d.getMinutes()).padStart(2, '0'); },
    // Den a hodina: „6:34“, „zítra 6:34“, „v pondělí 6:34“, za týden a dál „12. 1. 6:34“; form '' = „pondělí 6:34“ (od–do), 'to' = „(do) středy 6:34“
    dayText(ts, form = 'at') {
      const n = this.dayDiff(ts), d = new Date(ts * 1000), hm = this.hmText(ts);
      if (n <= 0) return hm;
      if (n === 1) return this.t('sq_day_tomorrow', hm);
      return (n < 7 ? this.t('sq_days' + (form && '_' + form)).split('|')[d.getDay()] : d.toLocaleDateString(this.uiLang === 'en' ? 'en-GB' : 'cs-CZ', { day: 'numeric', month: 'numeric' })) + ' ' + hm;
    },
    // Od–do: „14:02 – 17:42“, „22:10 – zítra 1:17“, „sobota 5:10 – 19:48“ (den se neopakuje)
    spanText(a, b) { return this.dayText(a, '') + ' – ' + (this.dayDiff(a) === this.dayDiff(b) ? this.hmText(b) : this.dayText(b, '')); },
    // Delší doba: „14 h“, „1 den 5 h“, „3 dny 17 h“, od 10 dnů jen dny
    daysText(sec) {
      const h = Math.max(1, Math.round(sec / 3600)), d = Math.floor(h / 24), n = d >= 10 ? 0 : h % 24;
      const days = d ? this.t('sq_n_days_' + (d === 1 ? '1' : (d < 5 ? '2' : '5')), d >= 10 ? Math.round(h / 24) : d) : '';
      return [days, n || !d ? n + ' h' : ''].filter(Boolean).join(' ');
    },
    // Doba ve větě: „24 min“, „1 h 24 min“, „14 h“, „1 den 5 h“
    durText(sec) {
      const m = Math.max(1, Math.round(sec / 60)), h = Math.floor(m / 60);
      if (h >= 24) return this.daysText(sec);
      return h >= 10 ? Math.round(m / 60) + ' h' : [h ? h + ' h' : '', m % 60 ? m % 60 + ' min' : ''].filter(Boolean).join(' ');
    },
    // Řádek plánu na kartě čekající úlohy: kdy začne, kde a kdy bude hotová, a proč. Stroj jen do 3 hodin – dál se ještě může změnit.
    jobPlanLine(job) {
      if (!this.sqOn || !job || job.status !== 'WAITING' || !this.showQueueEta || (job.cut && !job.cut.ok)) return null;
      const p = job.pl, now = this.srvNow(), e = (x) => this.escHtml(x);
      if (!p) return job.pin && job.pin[0] === 'only' && this.sq.ok ? { html: this.t('sq_line_pin', e(job.pin[1].join(', '))), why: '', off: true } : null;
      const y = p.y || [], w = e(p.w);
      const html = p.s <= now + 120 ? this.t('sq_line_now', w, this.whenText(p.e)) : (p.s <= now + 3 * 3600 ? this.t('sq_line_near', this.whenText(p.s), w, this.whenText(p.e)) : this.t('sq_line_far', this.whenText(p.s, true), this.whenText(p.e, true)));
      const due = ['due', 'late'].includes(y[0]);
      return { html, due, late: y[0] === 'late', why: y[0] ? this.t('sq_why_' + y[0], y[0] === 'wait' ? p.w : y[1], y[1], y[2] ? (due ? this.dayText(y[2], 'to') : this.whenText(y[2])) : '') : '' };
    },
    setQueueView(v) {
      this.queueView = v;
      if (v === 'plan' && this.hasActiveFilters) this.resetAllFilters();
      try { localStorage.setItem('hb_queue_view', v); } catch (e) { /* bez úložiště jen do obnovení stránky */ }
    },
    // ===== Zařazení ve frontě: kdy (hned teď, jako další, až nakonec, podle plánu) a kde (jen na, kromě, kdekoli) =====
    placeIcon(when, due) { return due ? 'flag' : ({ 1: 'chevron-double-up', 2: 'bolt', '-1': 'chevron-double-down' }[when] || 'place'); },
    placePinText(pin) { return pin && pin[1].length ? this.t(pin[0] === 'only' ? 'sq_chip_only' : 'sq_chip_not', pin[1].join(', ')) : ''; },
    placeLabel(job) {
      const v = [job.due ? this.t('sq_due_to', this.dayText(job.due, 'to')) : '', job.run_when ? this.t({ 1: 'sq_when_next', 2: 'sq_when_now', '-1': 'sq_when_last' }[job.run_when]) : '', this.placePinText(job.pin)].filter(Boolean);
      return this.t('sq_place') + (v.length ? ': ' + v.join(' · ') : '');
    },
    async placeToggle(id, ev) {
      if (this.place.id === id) { this.placeClose(); return; }
      const r = ev && ev.currentTarget ? ev.currentTarget.getBoundingClientRect() : null;
      this.place = { id, data: null, err: '', kind: null, names: [], up: Boolean(r && window.innerHeight - r.bottom < 520 && r.top > window.innerHeight - r.bottom), busy: false, due: null };
      if (id > 0) await this.placeLoad(id);
    },
    placeClose() { this.place = { id: 0, data: null, err: '', kind: '', names: [], up: false, busy: false, due: null }; },
    async placeLoad(id) {
      const r = await this.apiFetch(`/api/v2/jobs/${id}/place`);
      if (this.place.id !== id) return;
      if (!r || !r.ok) { this.place.err = this.t(r && r.status === 409 ? 'sq_err_gone' : 'toast_action_failed'); return; }
      const d = await r.json();
      this.place = { ...this.place, data: d, err: '', kind: d.pin[0], names: d.pin[1] };
    },
    placeIds() { return this.place.id > 0 ? [this.place.id] : this.selectedIds.filter(id => (this.state.queue || []).some(j => j.id === id && ['WAITING', 'PAUSED'].includes(j.status))); },
    async placeSet(body, close) {
      const ids = this.placeIds();
      if (!ids.length || this.place.busy) return;
      this.place.busy = true;
      this.pausePollingUntil = Date.now() + 1500;
      const r = await this.apiFetch('/api/v2/jobs/place', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ job_ids: ids, ...body }) });
      this.place.busy = false;
      this.pausePollingUntil = 0;
      if (!r || !r.ok) {
        const why = r && r.status === 409 ? await r.json().then(x => x.detail, () => '') : '';
        this.place.err = this.t(why === 'bad_due' ? 'sq_err_due' : (why ? 'sq_err_nobody' : 'toast_action_failed'));
        return;
      }
      this.place.err = '';
      for (const j of this.state.queue || []) {
        if (!ids.includes(j.id)) continue;
        if (body.when !== undefined) Object.assign(j, { run_when: body.when, due: 0 });
        if (body.due !== undefined) Object.assign(j, { run_when: 0, due: body.due });
        if (body.pin_mode !== undefined) j.pin = body.pin_mode && body.pin_workers.length ? [body.pin_mode, body.pin_workers] : null;
      }
      if (close) this.placeClose(); else if (this.place.id > 0) this.placeLoad(this.place.id);
      setTimeout(() => this.fetchState(true), 700);                       // Manager mezitím plán přepočítá
    },
    // Hotovo do (2.20.0-dev.4): den a hodina po půlhodinách. U jedné úlohy Manager rovnou řekne, jestli se to podle plánu stihne.
    dueDays() {
      return Array.from({ length: 14 }, (_, n) => {
        const d = new Date(this.srvNow() * 1000);
        d.setDate(d.getDate() + n);
        const t = this.t('sq_days').split('|')[d.getDay()] + ' ' + d.toLocaleDateString(this.uiLang === 'en' ? 'en-GB' : 'cs-CZ', { day: 'numeric', month: 'numeric' });
        return { n, t: n > 1 ? t : this.t(n ? 'sq_due_tomorrow' : 'sq_due_today') };
      }).filter(x => x.n || this.dueTimes(0).length);          // pozdě večer už se dnes nic nestihne
    },
    dueTimes(day = (this.place.due || {}).day) {
      const all = Array.from({ length: 48 }, (_, n) => String(n >> 1).padStart(2, '0') + (n % 2 ? ':30' : ':00')), now = (this.place.due || {}).time;
      if (day !== 0) return all;
      return all.filter(x => { const left = this.dueTs({ day: 0, time: x }) - this.srvNow(); return left > 600 || (left > 0 && x === now); });      // termín, který úloha má, zůstane vidět
    },
    dueTs(x) {
      const d = new Date(this.srvNow() * 1000), [h, m] = x.time.split(':').map(Number);
      d.setDate(d.getDate() + x.day);
      d.setHours(h, m, 0, 0);
      return Math.floor(d.getTime() / 1000);
    },
    placeDueOpen() {
      if (this.place.due) { this.place.due = null; return; }
      const job = (this.state.queue || []).find(j => j.id === this.place.id), now = this.srvNow();
      let at = Number((job && job.due) || 0);
      if (at <= now) {                                       // první večer ve 20:00, do kterého se film stihne
        at = Math.max(now + 1800, Number((this.place.data && this.place.data.soon) || 0));
        const x = { day: Math.max(0, this.dayDiff(at)), time: '20:00' };
        at = this.dueTs(x) >= at ? this.dueTs(x) : this.dueTs({ ...x, day: x.day + 1 });
      }
      const d = new Date(at * 1000);
      this.place.due = { day: Math.min(13, this.dayDiff(at)), time: String(d.getHours()).padStart(2, '0') + (d.getMinutes() < 30 ? ':00' : ':30'), end: 0, busy: false };
      this.placeDueCheck();
      this.$nextTick(() => { const el = document.querySelector('[data-place-due-form]'); if (el) el.scrollIntoView({ block: 'nearest' }); });
    },
    placeDuePick(k, v) {
      const x = this.place.due;
      x[k] = k === 'day' ? Number(v) : v;
      const all = this.dueTimes();
      if (!all.length) x.day = 1; else if (!all.includes(x.time)) x.time = all[0];
      this.placeDueCheck();
    },
    async placeDueCheck() {
      const id = this.place.id, x = this.place.due, ts = this.dueTs(x);
      Object.assign(x, { end: 0, busy: id > 0 });
      if (id <= 0) return;
      const r = await this.apiFetch(`/api/v2/jobs/${id}/place?due=${ts}`), d = r && r.ok ? await r.json() : null;
      if (this.place.id !== id || this.place.due !== x || this.dueTs(x) !== ts) return;
      Object.assign(x, { busy: false, end: d && d.when.due ? d.when.due.e : 0 });
    },
    placeDueNote() {                                         // [text, nestihne se]
      const x = this.place.due;
      if (!x || !x.end) return [this.t(x && x.busy ? 'sq_due_wait' : 'sq_due_note'), false];
      return x.end <= this.dueTs(x) ? [this.t('sq_due_ok', this.whenText(x.end)), false] : [this.t('sq_due_no', this.whenText(x.end)), true];
    },
    // Úloha, která už běží a má termín: do kdy, a jestli to podle odhadu stihne
    jobDueRun(job) {
      if (!job || !job.due || !RUNNING_STATES.includes(job.status)) return null;
      const late = Number(job.eta_sec || 0) > 0 && this.srvNow() + Number(job.eta_sec) > job.due;
      return { late, text: this.t('sq_due_to', this.dayText(job.due, 'to')) };
    },
    placeKind(k) {
      this.place.err = '';
      this.place.kind = k;
      if (!k) { this.place.names = []; this.placeSet({ pin_mode: '', pin_workers: [] }, false); }
    },
    placeWorker(name) {
      const n = this.place.names.includes(name) ? this.place.names.filter(x => x !== name) : [...this.place.names, name];
      this.place.names = n;
      this.placeSet({ pin_mode: n.length ? this.place.kind : '', pin_workers: n }, false);
    },
    sqOpenSettings() {
      this.switchTab('settings');
      this.setSettingsSection('general');
      this.$nextTick(() => setTimeout(() => { const el = document.querySelector('[data-sq-set]'); if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' }); }, 80));
    },
    async setSmartQueue(v) {
      if (this.sqMode === v || !this.state.settings) return;
      this.state.settings.smart_queue = v;
      await this.saveGlobalSettings();
      setTimeout(() => this.fetchState(true), 900);
    },
    // Rozlišení se zapnutou chytrou frontou neplatí (2.19.0-dev.4): zašedlé pole s vysvětlením. null = nastavení platí (fronta je vypnutá
    // nebo worker ještě nic nepřevedl)
    smartRes(w) {
      const lim = this.sqOn ? w.smart_limit : 'new';
      if (lim === undefined || lim === 'new') return null;
      const own = this.t({ '1080p': 'wrk_res_1080p', sd: 'wrk_res_sd', '720p': 'wrk_res_sd', '4k': 'wrk_res_4k' }[String(w.capability || '').toLowerCase()] || 'wrk_res_all');
      return { label: this.t(lim ? 'wrk_res_no4k' : 'wrk_res_smart'), tip: this.t('wrk_res_smart_tip', own),
        note: lim ? this.t('wrk_res_' + lim, Math.round(Number(w.telemetry?.ram_total_gb || 0))) : '' };
    },
    sqIdle(w) { return this.sqOn && Boolean(w && w.is_online && w.is_enabled && (this.sq.idle || []).includes(w.worker_name)); },
    jobEtaCls(job) {
      const r = this.jobEtaInfo(job);
      return (r && r.eta && Number(r.eta[3]) >= 2) ? 'border-slate-400 text-slate-100' : 'border-dashed border-slate-600 text-slate-400';
    },
    jobEtaTip(job) {
      const r = this.jobEtaInfo(job);
      if (!r) return '';
      const n = r.eta ? Number(r.eta[2] || 0) : 0;
      const basis = r.eta ? Number(r.eta[3] || 0) : 0;
      const why = basis >= 2 ? this.t(n >= 3 ? 'q_eta_basis_many' : 'q_eta_basis_few', n)
        : (basis === 1 ? this.t('q_eta_basis_others') : this.t('q_eta_basis_none'));
      const ovh = r.eta ? Number(r.eta[1] || 0) : 0;
      let tip = this.t('q_eta_tip', this.formatSecondsHM(r.sec), r.worker) + ' ' + why;
      if (ovh > 60) tip += ' ' + this.t('q_eta_tip_copy', this.formatSecondsHM(ovh));
      if (r.start > 60) tip += ' ' + this.t('q_eta_tip_start', this.formatSecondsHM(r.start));
      return tip;
    },
    jobDurLabel(job) {
      const d = Number(job?.video_duration_sec || 0);
      const f = Number(job?.source_duration_sec || 0);
      return f > 0 ? this.t('q_part_of', this.formatSecondsHM(d), this.formatSecondsHM(f)) : this.formatSecondsHM(d);
    },
    jobDurTip(job) {
      const f = Number(job?.source_duration_sec || 0);
      return f > 0 ? this.t('q_part_tip', this.formatSecondsHM(Number(job?.video_duration_sec || 0)), this.formatSecondsHM(f)) : '';
    },
    // ===== Vytížení grafiky (2.14): Monitoring – pruh a graf jako u CPU (telemetrie "gpu") =====
    workerGpuLoad(w) {
      const arr = Array.isArray(w?.telemetry?.gpu) ? w.telemetry.gpu : [];
      const vendors = arr.map(g => g?.vendor || '');
      return arr.filter(g => g && typeof g === 'object').map((g, i) => {
        const short = String(g.name || '').replace(/\((R|TM)\)/gi, '').replace(/\s+/g, ' ').trim() || 'GPU';
        const vl = HB_ENC_DEVICE_LABELS[g.vendor] || 'GPU';
        const dup = vendors.filter(v => v === g.vendor).length > 1;
        return {
          ...g, i, short,
          label: dup ? `${vl} ${vendors.slice(0, i + 1).filter(v => v === g.vendor).length}` : vl,
          util: (typeof g.util === 'number') ? g.util : null,
          hb: (typeof g.hb === 'number') ? g.hb : null,
        };
      });
    },
    // Vytížení jedné grafiky na kartě workeru (část Grafika): víc karet stejného výrobce → ta nejvytíženější.
    // vram = vlastní paměť karty ve tvaru jako RAM (ramPct, ramLevelBarCls); integrované grafiky ji nemají (sdílí RAM).
    gpuGroupLoad(w, key) {
      const arr = this.workerGpuLoad(w).filter(g => g.vendor === key);
      if (!arr.length) return null;
      const g = arr.reduce((a, b) => ((b.util ?? b.hb ?? 0) > (a.util ?? a.hb ?? 0) ? b : a));
      const tot = Number(g.mem_total_gb || 0);
      if (!(tot > 0)) return { ...g, vram: null };
      const used = Number(g.mem_used_gb || 0);
      return { ...g, vram: { ram_used_gb: used, ram_total_gb: tot, txt: `${used.toFixed(1)} / ${tot >= 4 ? tot.toFixed(0) : tot.toFixed(1)} GB` } };
    },
    gpuLoadTip(g) {
      if (!g) return '';
      const parts = [g.name || 'GPU'];
      if (g.util != null) parts.push(this.t('mon_gpu_tip_util', g.util.toFixed(1)));
      if (typeof g.enc === 'number') parts.push(this.t('mon_gpu_tip_enc', g.enc.toFixed(1)));
      if (g.hb != null) parts.push(this.t('mon_gpu_tip_hb', g.hb.toFixed(1)));
      if (g.mem_total_gb) parts.push(`VRAM ${Number(g.mem_used_gb || 0).toFixed(1)} / ${g.mem_total_gb} GB`);
      if (g.util == null) parts.push(this.t('mon_gpu_no_util'));
      if (g.hb == null) parts.push(this.t('mon_gpu_no_hb'));
      return parts.join('\n');
    },
    // ===== Sloty grafiky (2.14): úlohy na grafice mimo sloty procesoru, gpu_slots míst na každé grafice =====
    encDeviceOf(id) {
      const e = String(id || '').toLowerCase();
      return e.startsWith('nvenc_') ? 'nvidia' : (e.startsWith('qsv_') ? 'intel' : (e.startsWith('vce_') ? 'amd' : ''));
    },
    workerGpuDevices(w) {
      return [...new Set((w?.hw_encoders || []).map(e => this.encDeviceOf(e)).filter(Boolean))];
    },
    workerHasGpu(w) { return this.workerGpuDevices(w).length > 0; },
    // Sloty grafiky po kartách (2.14): výrobce grafiky → počet úloh najednou; chybí = společné gpu_slots
    gpuSlotsFor(w, dev) {
      const m = w?.gpu_slots_dev || {};
      const v = (m[dev] !== undefined && m[dev] !== null) ? m[dev] : (w?.gpu_slots ?? 1);
      return Math.max(0, Math.min(4, parseInt(v, 10) || 0));
    },
    setGpuSlotsFor(w, dev, val) {
      const n = Math.max(0, Math.min(4, parseInt(val, 10) || 0));
      w.gpu_slots_dev = { ...(w.gpu_slots_dev || {}), [dev]: n };
      this.saveWorkerPolicy(w, { gpu_slots_dev: { [dev]: n } });
    },
    gpuCapTotal(w) { return this.workerGpuDevices(w).reduce((s, d) => s + this.gpuSlotsFor(w, d), 0); },
    gpuUsedTotal(w) { return Object.values(w?.gpu_used || {}).reduce((s, n) => s + (Number(n) || 0), 0); },
    gpuUsedTip(w) {
      const devs = this.workerGpuDevices(w);
      const parts = devs.map(d => `${HB_ENC_DEVICE_LABELS[d] || d}: ${Number((w?.gpu_used || {})[d] || 0)}/${this.gpuSlotsFor(w, d)}`);
      return [this.t('wrk_gpu_slots_tip'), ...parts].join('\n');
    },
    // ===== Test grafiky (2.14): řádek „Grafika“ na kartě workeru =====
    // w.gpu sestaví Manager (manager_core.worker_gpu_summary): grafiky, kodéry s popisky a stav testu.
    gpuEncShort(e) {
      return String(e?.label || e?.id || '').replace(/\s*\([^)]*\)\s*$/, '') || e?.id || '';
    },
    gpuEncTip(e) {
      if (!e) return '';
      if (!e.ok) return this.t('wrk_gpu_enc_fail_tip', e.label || e.id, e.id, e.why || '?');
      if (e.blocked_s > 0) return this.t('wrk_gpu_enc_blocked_tip', e.id, Math.ceil(e.blocked_s / 60));
      return this.t('wrk_gpu_enc_ok_tip', e.label || e.id, e.id);
    },
    workerGpuGroups(w) {
      const g = w?.gpu;
      if (!g) return [];
      const groups = [];
      const byVendor = {};
      for (const d of (g.devices || [])) {
        let grp = byVendor[d.vendor];
        if (!grp) {
          grp = byVendor[d.vendor] = { key: d.vendor, names: [], tips: [], noAccess: false, encoders: [] };
          groups.push(grp);
        }
        grp.names.push(d.name || d.label || d.vendor);
        if (d.driver) grp.tips.push(`${d.name || d.label}: ${d.driver}`);
        if (d.access === false) grp.noAccess = true;
      }
      for (const e of (g.encoders || [])) {
        let grp = byVendor[e.device];
        if (!grp) {
          grp = byVendor[e.device] = { key: e.device, names: [HB_ENC_DEVICE_LABELS[e.device] || e.device], tips: [], noAccess: false, encoders: [] };
          groups.push(grp);
        }
        grp.encoders.push(e);
      }
      return groups.map(x => ({ ...x, name: x.names.join(' + '), tip: x.tips.join('\n') }));
    },
    // Řádky compose pro grafiku v Linux workeru (okno Přidat worker). Intel: zařízení /dev/dri (root v kontejneru
    // k němu má přístup bez group_add); PERFMON = celkové vytížení Intelu z čítačů i915. NVIDIA: rezervace zařízení –
    // ovladač dodá NVIDIA Container Toolkit, video část (NVENC) zapíná NVIDIA_DRIVER_CAPABILITIES v obrazu workeru.
    // Ověřovací příkaz na počítači pro grafiku (2.15.0-dev.11) a odkaz na návod v dokumentaci. Verze :dev odkazuje
    // do větve dev (sekce tam je dřív než ve vydání), ostatní do main.
    linuxGpuCheckCmd(key) {
      if (key === 'nvidia') return 'docker run --rm --gpus all ubuntu nvidia-smi';
      return key === 'intel' ? 'ls /dev/dri' : '';
    },
    // Volba grafiky v okně Přidat worker → Linux (2.15.0-dev.12): Intel a NVIDIA jdou zapnout zároveň, Žádná obě vypne.
    linGpuOn(m, key) {
      const on = Array.isArray(m?.linGpus) ? m.linGpus : [];
      return key === 'none' ? !on.length : on.includes(key);
    },
    toggleLinGpu(m, key) {
      if (!m) return;
      const on = new Set(Array.isArray(m.linGpus) ? m.linGpus : []);
      if (key === 'none') on.clear();
      else if (on.has(key)) on.delete(key);
      else on.add(key);
      m.linGpus = ['intel', 'nvidia'].filter(k => on.has(k));
      if (!on.has('intel')) m.linGpuPerfmon = false;
    },
    // Ověřovací příkazy pro zvolené grafiky (každá svůj řádek a kopírování)
    linuxGpuChecks(m) {
      return ['intel', 'nvidia'].filter(k => this.linGpuOn(m, k))
        .map(k => ({ key: k, lbl: 'add_wrk_lin_gpu_check_' + k, cmd: this.linuxGpuCheckCmd(k) }));
    },
    linuxGpuDocsUrl() {
      const base = String(this.state?.ghcr_images?.project_url || 'https://github.com/maseklab/hb-cluster').replace(/\/+$/, '');
      const branch = /-dev\b/.test(String(this.state?.manager_version || '')) ? 'dev' : 'main';
      return this.uiLang === 'cs' ? `${base}/blob/${branch}/docs/cs/workers.md#grafika-beta` : `${base}/blob/${branch}/docs/workers.md#graphics-card-beta`;
    },
    linuxGpuComposeLines(m, cs) {
      const out = [];
      if (this.linGpuOn(m, 'intel')) {
        out.push(`    devices:`,
                 `      - /dev/dri:/dev/dri                                   # ${cs ? 'Grafika Intel (Quick Sync)' : 'Intel graphics (Quick Sync)'}`);
        if (m.linGpuPerfmon) {
          out.push(`    cap_add:`,
                   `      - PERFMON                                             # ${cs ? 'Celkové vytížení grafiky Intel (bez toho jen převody HB)' : 'Total load of the Intel graphics (otherwise HB encodes only)'}`);
        }
      }
      if (this.linGpuOn(m, 'nvidia')) {
        out.push(
          `    deploy:`,
          `      resources:`,
          `        reservations:`,
          `          devices:`,
          `            - driver: nvidia                                # ${cs ? 'Grafika NVIDIA (NVENC) – na počítači musí být NVIDIA Container Toolkit' : 'NVIDIA graphics (NVENC) – needs the NVIDIA Container Toolkit on the computer'}`,
          `              count: all`,
          `              capabilities: [gpu]`
        );
      }
      return out;
    },
    // Linux worker: grafika je v počítači, ale kontejner k ní nemá přístup – návod „Jak zapnout“ na kartě (2.15.0-dev.11):
    // řádky do compose stejné jako v okně Přidat worker (bez komentářů, odsazení služby), přepínač pro docker run a u NVIDIA
    // ověření na počítači. AMD ne – na Linuxu převádět neumí, /dev/dri by nic nepřidal. Windows grafiku nepředává.
    workerGpuFix(w, g) {
      if (!g?.noAccess || w?.is_windows !== false || (g.key !== 'intel' && g.key !== 'nvidia')) return null;
      const m = { linGpus: [g.key], linGpuPerfmon: false };
      const yaml = this.linuxGpuComposeLines(m, this.uiLang === 'cs').map(l => l.replace(/\s+#.*$/, '')).join('\n');
      return { key: g.key, yaml, cli: g.key === 'nvidia' ? '--gpus all' : '--device /dev/dri:/dev/dri', check: this.linuxGpuCheckCmd(g.key) };
    },
    gpuFixKey(w, g) { return `${w?.worker_name || ''}|${g?.key || ''}`; },
    toggleGpuFix(w, g) {
      const k = this.gpuFixKey(w, g);
      this.gpuFixOpen = { ...this.gpuFixOpen, [k]: !this.gpuFixOpen[k] };
    },
    // Celkové vytížení grafiky Intel na Linuxu (2.15.0-dev.13): worker hlásí, proč chybí (util_na) → u pruhu vytížení
    // „Jak zapnout“. 2.15.0-dev.15 – jen chybějící krok: perfmon = řádky do compose (stejné jako v okně Přidat worker,
    // bez komentáře; je-li na počítači perf_event_paranoid ≥ 3, navíc příkazy pro počítač), paranoid = jen příkazy pro
    // počítač (PERFMON kontejner má, blokuje Debian), other = vysvětlení a odkaz na dokumentaci. Starší worker bez hodnoty
    // paranoid (legacy): compose a obecná věta o Debianu jako v dev.14.
    workerGpuPmFix(w, g, gl) {
      if (w?.is_windows !== false || g?.key !== 'intel' || !gl || gl.util != null) return null;
      const why = gl.util_na;
      if (!['perfmon', 'paranoid', 'other'].includes(why)) return null;
      const par = Number.isInteger(gl.paranoid) ? gl.paranoid : null;
      const out = {
        why, par, parTxt: par == null ? '?' : String(par), cap: why === 'perfmon',
        host: why === 'paranoid' || (why === 'perfmon' && par != null && par >= 3),
        legacy: why === 'perfmon' && par == null, hostCmd: this.perfParanoidCmd(), yaml: '', cli: '',
      };
      if (out.cap) {
        const lines = this.linuxGpuComposeLines({ linGpus: ['intel'], linGpuPerfmon: true }, this.uiLang === 'cs').map(l => l.replace(/\s+#.*$/, ''));
        const i = lines.indexOf('    cap_add:');
        out.yaml = (i >= 0 ? lines.slice(i) : ['    cap_add:', '      - PERFMON']).join('\n');
        out.cli = '--cap-add PERFMON';
      }
      return out;
    },
    // Jednorázové nastavení počítače pro celkové vytížení grafiky Intel (stejné jako v dokumentaci, Grafika (beta)).
    perfParanoidCmd() {
      return "echo 'kernel.perf_event_paranoid = 2' | sudo tee /etc/sysctl.d/60-perf-event-paranoid.conf\nsudo sysctl -p /etc/sysctl.d/60-perf-event-paranoid.conf";
    },
    toggleGpuPm(w, g) {
      const k = this.gpuFixKey(w, g);
      this.gpuPmOpen = { ...this.gpuPmOpen, [k]: !this.gpuPmOpen[k] };
    },
    // Dekóduje procesor místo grafiky (2.15.0-dev.13): 'failed' = dekódování na grafice tu selhalo, 'lost' = grafika
    // u vyjmenovaných formátů vynechávala snímky (2.17.0-dev.9).
    // Jen když je dekódování na grafice zapnuté a výrobce má funkční kodér.
    gpuHwdecWhy(w, g) {
      if (this.state?.settings?.gpu_hw_decode === false) return '';
      const why = w?.gpu?.hwdec?.[g?.key];
      if (!why || !(g?.encoders || []).some(e => e.ok)) return '';
      return why === 'lost' ? why : 'failed';
    },
    gpuHwdecFmt(w, g) { return (w?.gpu?.hwdec_fmt?.[g?.key] || []).join(', '); },
    workerGpuStatus(w) {
      const g = w?.gpu;
      if (!g) return null;
      const pend = this.gpuRetestPending[w.worker_name];
      if (g.state === 'running' && Array.isArray(g.prog)) {
        return { text: this.t('wrk_gpu_st_running', Math.min(g.prog[0] + 1, g.prog[1]), g.prog[1]), cls: 'text-sky-300', busy: true };
      }
      if (pend && pend.ts === (g.ts || 0) && Date.now() - pend.at < 180000) {
        return { text: this.t('wrk_gpu_st_pending'), cls: 'text-sky-300', busy: true };
      }
      if (g.state === 'waiting') return { text: this.t('wrk_gpu_st_waiting'), cls: 'text-sky-300' };
      if (g.state === 'pending' && !(g.encoders || []).length) return { text: this.t('wrk_gpu_st_pending'), cls: 'text-slate-400' };
      // Linux worker bez kodérů grafiky (2.15, část B): jen AMD (předaná i nepředaná) → HandBrake na Linuxu kóduje na AMD
      // jen přes AMF z ovladače AMD (v kontejneru není) – informace, ne chyba; Intel / NVIDIA bez přístupu vysvětlí poznámka u nich
      if (g.state === 'no_encoders' && w.is_windows === false) {
        const devs = g.devices || [];
        const usable = devs.filter(d => d.access !== false);
        const amdOnly = list => list.length && list.every(d => d.vendor === 'amd');
        if (amdOnly(devs) || amdOnly(usable)) return { text: this.t('wrk_gpu_st_lin_amd'), cls: 'text-slate-400' };
        if (devs.length && !usable.length) return null;
        return { text: this.t('wrk_gpu_st_no_encoders'), tip: this.t('wrk_gpu_st_no_encoders_tip_lin'), cls: 'text-amber-300', detail: String(g.why || '') };
      }
      // detail = proč HandBrakeCLI kodéry grafiky nenabízí, jeho vlastními slovy (2.15.0-dev.11), např. „Cannot load libnvidia-encode.so.1“
      if (g.state === 'no_encoders') return { text: this.t('wrk_gpu_st_no_encoders'), tip: this.t('wrk_gpu_st_no_encoders_tip'), cls: 'text-amber-300', detail: String(g.why || '') };
      if (g.state === 'no_hb') return { text: this.t('wrk_gpu_st_no_hb'), cls: 'text-amber-300' };
      if (g.state === 'error') return { text: this.t('wrk_gpu_st_error', g.why || '?'), cls: 'text-amber-300' };
      return null;
    },
    async triggerGpuRetest(w) {
      const name = w.worker_name;
      const r = await this.apiFetch(`/api/v2/workers/${encodeURIComponent(name)}/gpu_retest`, { method: 'POST' });
      if (r.ok) {
        const d = await r.json().catch(() => ({}));
        if (d.queued) {
          this.gpuRetestPending[name] = { at: Date.now(), ts: w.gpu?.ts || 0 };
          this.toast(this.t('toast_gpu_retest_sent', name), 'success');
          return;
        }
      }
      this.toast(this.t('toast_action_failed'), 'error');
    },
    workersBubbleSignature() {
      return this.headerBubbleUniformWidthPx + ':' + this.workersNameSignature();
    },
    // Na čem závisí šířka bublin: jména online workerů (stav ne – ikony mají pevnou rezervu)
    workersNameSignature() {
      return this.onlineWorkers.map(w => w.worker_name).join('|') + '|' + this.uiLang;
    },
    // Skutečná šířka tečky a celého jména (i zkráceného) + rezerva na ikony a okraje – nejširší bublina určí šířku všech
    measureBubbleContent() {
      const bEl = this.$refs.headerBubbles;
      if (!bEl || this.effectiveWorkersView !== 'bubbles') return;
      let need = 0;
      for (const btn of bEl.children) {
        const row = btn.firstElementChild;
        const name = row && row.querySelector('.hb-bubble-name');
        if (!name) continue;
        const dot = row.querySelector('.hb-bubble-dot');
        const bs = getComputedStyle(btn);
        const frame = ['paddingLeft', 'paddingRight', 'borderLeftWidth', 'borderRightWidth'].reduce((a, k) => a + (parseFloat(bs[k]) || 0), 0);
        const gap = parseFloat(getComputedStyle(row).columnGap) || 0;
        const w = (dot ? dot.getBoundingClientRect().width + gap : 0) + name.scrollWidth + gap + BUBBLE_ICON_RESERVE_PX;
        need = Math.max(need, Math.ceil(w + frame + 2));
      }
      const sig = this.workersNameSignature();
      const bc = this.bubbleContent;
      if (need > 0 && (bc.sig !== sig || Math.abs(bc.px - need) > 1)) {
        this.bubbleContent = { sig, px: need };
        this.$nextTick(() => this.recalcHeaderWorkersFit());
      }
    },
    // Jediné místo, které určuje stavovou barvu workeru (čipy v hlavičce, Monitoring, Workery).
    // Modrá = v klidu, zelená = pracuje, oranžová = chce pozornost, červená = chyba / offline, fialová pulzace = aktualizace.
    workerStatusInfo(w) {
      const missing = this.workerMissingTools(w);
      const offline = !w?.is_online;
      const coming = missing.length > 0 && this.workerToolsComing(w);
      const err = offline || (missing.length > 0 && !coming);
      const heldDisk = (w?.held_disk_jobs_count || 0) > 0;
      const premuxNotReady = Boolean(this.state?.settings?.smart_premux) && !this.isWorkerPremuxReady(w) && !this.workerToolsComing(w);
      const intakeOff = !w?.is_enabled || Boolean(this.state?.maintenance_mode);
      // pozastavené všechny jeho převody: nepracuje, čeká na pokyn – oranžově (2.15.0-dev.9)
      const frozen = this.workerFrozenJobsCount(w);
      const frozenAll = frozen > 0 && frozen >= Number(w?.active_jobs_count || 0);
      const noStorage = w?.storage === 'wait';      // zadané složky nevidí, úlohy nedostává (2.16.0-dev.20)
      const warn = intakeOff || heldDisk || premuxNotReady || frozenAll || noStorage;
      const enc = (w?.active_jobs_count || 0) > 0;
      const needsUpd = this.needsWorkerUpdate(w);
      const updSuffix = needsUpd ? ' · ' + this.t('st_reason_update') : '';
      // Worker se odhlásil sám (2.16.0-dev.19): vypnutý nebo uspaný počítač, ukončený program, zastavený kontejner – není to chyba
      const left = offline ? this.workerLeft(w) : null;
      if (left) {
        return left.sleep
          ? { boxCls: 'bg-slate-900/90 border-indigo-800', dotCls: 'bg-indigo-400', lineCls: 'text-indigo-200', updateGlowCls: '',
              cardCls: 'border-indigo-800/80', stripeCls: 'border-l-4 border-l-indigo-500', reason: left.text + updSuffix, sleeping: true, left }
          : { boxCls: 'bg-slate-900/90 border-slate-700', dotCls: 'bg-slate-500', lineCls: 'text-slate-300', updateGlowCls: '',
              cardCls: 'border-slate-700', stripeCls: 'border-l-4 border-l-slate-600', reason: left.text + updSuffix, left };
      }
      // Windows worker, který smí nechat PC usnout a je offline: spíš spí, než že by byla chyba
      const ws = w?.windows_settings || {};
      if (offline && w?.is_windows === true && ws.reported && ws.sleep_prevention_mode && ws.sleep_prevention_mode !== 'always') {
        return { boxCls: 'bg-slate-900/90 border-indigo-800', dotCls: 'bg-indigo-400', lineCls: 'text-indigo-200', updateGlowCls: '',
                 cardCls: 'border-indigo-800/80', stripeCls: 'border-l-4 border-l-indigo-500', reason: this.t('st_reason_sleeping') + updSuffix, sleeping: true };
      }
      if (err) {
        const reason = offline ? this.t('st_reason_offline') : this.t('st_reason_missing_tools', missing.join(', '));
        return { boxCls: 'bg-rose-950/90 border-rose-700', dotCls: 'bg-rose-400 hb-sync-pulse', lineCls: 'text-rose-200', updateGlowCls: '',
                 cardCls: 'border-rose-700/80', stripeCls: 'border-l-4 border-l-rose-500', reason: reason + updSuffix };
      }
      if (warn) {
        const reason = heldDisk ? this.t('st_reason_held_disk') : (frozenAll ? this.t('st_reason_frozen')
          : (intakeOff ? this.t('st_reason_intake_off') : (noStorage ? this.t('st_reason_storage') : this.t('st_reason_premux'))));
        return { boxCls: 'bg-amber-900/90 border-amber-700', dotCls: 'bg-amber-400 hb-sync-pulse', lineCls: 'text-amber-200', updateGlowCls: needsUpd ? 'hb-bubble-upd-amber' : '',
                 cardCls: 'border-amber-700/80', stripeCls: 'border-l-4 border-l-amber-400', reason: reason + updSuffix };
      }
      if (coming) {   // stahuje nástroje ze sady – není to chyba
        return { boxCls: 'bg-sky-950/90 border-sky-700/80', dotCls: 'bg-sky-400 hb-sync-pulse', lineCls: 'text-sky-200', updateGlowCls: '',
                 cardCls: 'border-sky-800/80', stripeCls: 'border-l-4 border-l-sky-500', reason: this.t('st_reason_tools_sync') + updSuffix };
      }
      if (enc) {
        return { boxCls: 'bg-emerald-900/90 border-emerald-700', dotCls: 'bg-emerald-400', lineCls: 'text-emerald-200', updateGlowCls: needsUpd ? 'hb-bubble-upd-green' : '',
                 cardCls: 'border-emerald-700/80', stripeCls: 'border-l-4 border-l-emerald-500', reason: this.t('st_reason_working', w.active_jobs_count) + updSuffix };
      }
      return { boxCls: 'bg-sky-950/90 border-sky-700/80', dotCls: 'bg-sky-400', lineCls: 'text-sky-200', updateGlowCls: needsUpd ? 'hb-bubble-upd-blue' : '',
               cardCls: 'border-sky-800/80', stripeCls: 'border-l-4 border-l-sky-500', reason: this.t('st_reason_idle') + updSuffix };
    },
    // Proč je worker pryč, když to sám nahlásil (2.16.0-dev.19): {text, tip, icon, sleep} nebo null
    workerLeft(w) {
      const l = w && !w.is_online ? w.left : null;
      if (!l || !l.reason) return null;
      const sleep = l.reason === 'sleep';
      return { text: this.t('st_left_' + l.reason), tip: this.t('st_left_tip', this.formatLastSeen(l.ts)), icon: sleep ? 'moon' : 'power', sleep };
    },
    // Probudit (2.19.0-dev.4): { busy budí se, fail neozval se, tip, failTip }; null = probudit nejde (běží, neznáme jeho síťovou kartu)
    workerWake(w) {
      const k = (w && !w.is_online && w.wake) || {};
      if (!k.can && !k.on) return null;
      const off = (w.left || {}).reason === 'shutdown', win = w.is_windows === true, lan = win && ((w.windows_settings || {}).caps || {}).wake_lan === 'off';
      return { busy: Boolean(k.on), fail: Boolean(k.fail) && !k.on,
        tip: [this.t('wake_tip'), lan && !off ? this.t('wake_tip_lan') : '', win && off ? this.t('wake_tip_off') : ''].filter(Boolean).join('\n'),
        failTip: this.t('wake_fail_tip') + (win ? '\n' + this.t('wake_fail_win') : '') };
    },
    async wakeWorker(w) {
      const r = await this.apiFetch(`/api/v2/workers/${encodeURIComponent(w.worker_name)}/wake`, { method: 'POST' });
      if (r && r.ok) {
        w.wake = { ...w.wake, on: Math.round(this.srvNow()) };
        this._waking = { ...this._waking, [w.worker_name]: true };
        return;
      }
      const d = r ? await r.json().catch(() => ({})) : {};
      if (d.detail !== 'online') this.toast(this.t('toast_wake_no', w.worker_name), 'error');
      this.fetchState(true);
    },
    // Jak dopadlo buzení, které se spustilo v tomhle okně (volá se po každém načtení stavu)
    wakeNote() {
      for (const n of Object.keys(this._waking || {})) {
        const w = (this.state.workers || []).find(x => x.worker_name === n), k = (w && w.wake) || {};
        if (w && !w.is_online && k.on) continue;
        if (w && w.is_online) this.toast(this.t('toast_wake_ok', n), 'success');
        else if (k.fail) this.toast(this.t('toast_wake_fail', n), 'warn');
        delete this._waking[n];
      }
    },
    // Štítek Online / Offline na kartě workeru
    workerOnlineChip(w) {
      if (w?.is_online) return { text: 'Online', cls: 'hb-chip-emerald', tip: '', icon: '' };
      const left = this.workerLeft(w);
      if (left) return { text: left.text, cls: left.sleep ? 'hb-chip-indigo cursor-help' : 'hb-chip-slate cursor-help', tip: left.tip, icon: left.icon };
      if (this.workerStatusInfo(w).sleeping) {
        return { text: this.t('st_reason_sleeping'), cls: 'hb-chip-indigo cursor-help', tip: this.t('st_reason_sleeping_tip'), icon: 'moon' };
      }
      return { text: 'Offline', cls: 'hb-chip-rose', tip: '', icon: '' };
    },
    // Barva systémové RAM: neutrální, oranžová nad 90 %, červená nad 97 %.
    ramLevel(t) {
      const tot = Number(t?.ram_total_gb || 0);
      const p = tot > 0 ? Number(t?.ram_used_gb || 0) / tot : 0;
      return p > 0.97 ? 'crit' : (p > 0.90 ? 'warn' : 'ok');
    },
    ramLevelBarCls(t, okCls = 'bg-slate-300') {
      const l = this.ramLevel(t);
      return l === 'crit' ? 'bg-rose-500' : (l === 'warn' ? 'bg-amber-400' : okCls);
    },
    ramLevelTextCls(t) {
      const l = this.ramLevel(t);
      return l === 'crit' ? 'text-rose-400' : (l === 'warn' ? 'text-amber-400' : 'text-slate-300');
    },
    workerFrozenJobsCount(w) {
      return this.frozenJobsByWorker[w?.worker_name] || 0;
    },
    // Ikony stavu v bublině workeru (hlavička i postranní panel) místo textových štítků (2.15.0-dev.9). Stejné ikony
    // vysvětluje tooltip bubliny (tip). monitoring = klik na ikonu otevře Monitoring (nástroje).
    workerBubbleIcons(w) {
      const out = [];
      const missing = this.workerMissingTools(w);
      const coming = missing.length > 0 && this.workerToolsComing(w);
      const upd = this.needsWorkerUpdate(w);
      if (upd) out.push({ k: 'upd', icon: 'arrow-up-thin', cls: 'text-violet-300 hb-sync-pulse' });
      if ((!upd && this.workerPendingBinaries(w).length > 0) || coming) {
        out.push({ k: 'sync', icon: 'arrow-down-thin', cls: 'text-sky-300 hb-sync-pulse', monitoring: coming,
                   tip: coming ? this.t('st_reason_tools_sync') : '', tipCls: 'sky' });
      }
      if (missing.length > 0 && !coming) {
        out.push({ k: 'tools', icon: 'tool', cls: 'text-rose-300 hb-sync-pulse', monitoring: true,
                   tip: this.t('st_reason_missing_tools', missing.join(', ')), tipCls: 'rose' });
      }
      if (w?.storage === 'relay') {
        out.push({ k: 'relay', icon: 'relay', cls: w.storage_lost ? 'text-amber-200' : 'text-sky-300', tip: this.workerRelayTip(w), tipCls: w.storage_lost ? 'amber' : 'sky' });
      }
      if (w?.is_online && w?.storage === 'wait') {
        out.push({ k: 'storage', icon: 'folder', cls: 'text-amber-200 hb-sync-pulse', tip: this.t('wrk_storage_wait_tip'), tipCls: 'amber' });
      }
      const held = Number(w?.held_disk_jobs_count || 0);
      if (held > 0 && this.workerLeft(w)) {
        // odhlášený worker si hotový film nechal a uloží ho, až se vrátí – nečeká se na disk (2.16.0-dev.31)
        out.push({ k: 'disk', icon: 'disk-hold', cls: 'text-indigo-200', n: held,
                   tip: this.t('st_reason_held_left', held), tipCls: 'sky' });
      } else if (held > 0) {
        out.push({ k: 'disk', icon: 'disk-hold', cls: 'text-amber-200 hb-sync-pulse', n: held,
                   tip: `${this.t('st_reason_held_disk')} – ${held}×`, tipCls: 'amber' });
      }
      if (this.workerShowsPremuxChip(w)) out.push({ k: 'premux', icon: 'disc', cls: 'text-amber-200', tip: this.t('st_reason_premux'), tipCls: 'amber' });
      if (!w?.is_enabled || this.state?.maintenance_mode) {
        const act = Number(w?.active_jobs_count || 0);
        out.push({ k: 'intake', icon: 'intake-off', cls: 'text-amber-200 hb-sync-pulse', n: act,
                   tip: act > 0 ? this.t('wrk_bubble_draining', act) : this.t('wrk_bubble_intake_off'), tipCls: 'amber' });
      }
      const frozen = this.workerFrozenJobsCount(w);
      if (frozen > 0) out.push({ k: 'frozen', icon: 'pause', cls: 'text-amber-200', tip: this.t('wrk_bubble_frozen', frozen), tipCls: 'amber' });
      return out;
    },
    onBubbleIconClick(ev, ic) {
      if (!ic?.monitoring) return;
      ev.stopPropagation();
      this.switchTab('monitoring');
    },
    showWorkerBubbleTip(ev, w) {
      const el = ev?.currentTarget;
      if (!el || !w) return;
      const rect = el.getBoundingClientRect();
      const t = w.telemetry || {};
      const d = t.diag || {};
      const needsUpd = this.needsWorkerUpdate(w);
      const pendingTools = this.workerPendingToolNames(w);
      const syncingTools = pendingTools.length > 0;
      // každá ikona stavu v bublině má v tooltipu řádek se stejnou ikonou a vysvětlením (šipky mají vlastní bloky výše)
      const lines = this.workerBubbleIcons(w).filter(ic => ic.tip && !(ic.k === 'sync' && syncingTools));
      const tipW = 310;
      const tipH = 98 + (needsUpd ? 44 : 0) + (syncingTools ? 40 : 0) + lines.length * 40;
      let left = rect.left + (rect.width / 2) - (tipW / 2);
      left = Math.max(12, Math.min((window.innerWidth || 1280) - tipW - 12, left));
      let top = rect.bottom + 10;
      if (top + tipH > (window.innerHeight || 800) - 12) {
        top = Math.max(12, rect.top - tipH - 10);
      }
      this.workerBubbleTip = {
        visible: true,
        x: Math.round(left),
        y: Math.round(top),
        workerName: w.worker_name,
        version: String(w.version || '?'),
        targetVersion: String(this.state?.worker_target_version || '?'),
        needsUpdate: needsUpd,
        lines,
        syncingTools,
        pendingTools,
        pendingToolsCount: pendingTools.length,
        activeJobs: Number(w.active_jobs_count || 0),
        usedSlots: Number(w.used_slots || 0),
        maxSlots: Number(w.max_slots || 0),
        cpuLine: this.formatWorkerBubbleCpu(w),
        ramLine: this.formatWorkerBubbleRam(w),
        diagLine: `HB: ${(!d.hb_version || d.hb_version === 'CHYBÍ' || d.hb_version === 'MISSING') ? 'MISSING' : ('v' + String(d.hb_version).replace(/^v/, ''))} | MKV: v${d.mkv_version || '?'} | 7z: v${d.sevenzip_version || '?'}`
      };
    },
    hideWorkerBubbleTip() {
      if (this.workerBubbleTip && this.workerBubbleTip.visible) {
        this.workerBubbleTip.visible = false;
      }
    },
    syncPulseAnimations() {
      // Sjednocení fází všech pulzujících prvků (bubliny workerů, tečky, šipky, notifikace),
      // aby dynamicky přimontované elementy vždy blikaly přesně ve stejném taktu.
      try {
        if (typeof document === 'undefined' || typeof document.getAnimations !== 'function') return;
        for (const anim of document.getAnimations()) {
          const name = anim && anim.animationName ? String(anim.animationName) : '';
          if (name === 'hbSyncPulse' || name.startsWith('hbPulseUpd') || name === 'hbNotifPulse') {
            if (anim.startTime === null || Math.abs(anim.startTime) > 1) {
              anim.startTime = 0;
            }
          }
        }
      } catch (e) {}
    },
    checkHeaderWorkersOverflow() {
      this.recalcHeaderWorkersFit();
    },
    recalcHeaderWorkersFit() {
      // Deterministický výpočet místa v 1. řádku hlavičky (mezi logem vlevo a akčními tlačítky vpravo):
      // používáme klidovou šířku pravých tlačítek + pevnou rezervu (185 px) pro hover rozbalení,
      // aby najetí myší na Ko-fi / Pauzu / Příjem úloh nikdy neposunulo bubliny workerů mimo hlavičku.
      this.windowWidth = window.innerWidth;
      if (this.windowWidth >= 1024) this.measureBubbleContent();                // na telefonu bubliny nejsou, měření by jen zdržovalo (2.20.0-dev.18)
      if (this.workersPlacementMode !== 'auto') return;
      const n = this.onlineWorkers.length;
      if (n === 0) { this.headerOverflowing = false; return; }
      if (this.windowWidth < 1024) { this.headerOverflowing = true; return; }
      const rEl = this.$refs.headerTopRow;
      const lEl = this.$refs.headerLogoBox;
      const rightEl = this.$refs.headerRightActions;
      if (!rEl || !lEl) return;
      const rowGap = 8;
      let rightCollapsedW = rightEl ? rightEl.offsetWidth : 0;
      if (rightEl) {
        rightEl.querySelectorAll('.bulk-stop-expand:not(.is-confirm)').forEach(sp => {
          if (sp.offsetWidth > 0) rightCollapsedW = Math.max(0, rightCollapsedW - sp.offsetWidth - 8);
        });
      }
      const rightExpandReserve = 175; // popisek kafe/pivo je ve skutečnosti užší než 175 px; se 185 se 4 workery nevešly ani na velkém monitoru (chyběl 1 px)
      const avail = rEl.clientWidth - lEl.offsetWidth - rightCollapsedW - rightExpandReserve - rowGap * 2 - 8;
      const sig = this.workersBubbleSignature();
      const bm = this.bubblesMeasure;
      const uniformW = this.headerBubbleUniformWidthPx;
      const deterministicW = n * uniformW + 6 * Math.max(0, n - 1) + 8;
      const bEl = this.$refs.headerBubbles;
      if (bEl && bEl.children && bEl.children.length === n) {
        let measured = 0;
        for (const ch of bEl.children) measured += Math.max(uniformW, ch.offsetWidth);
        measured += 6 * Math.max(0, n - 1) + 8;
        if (measured > 0) { bm.sig = sig; bm.needW = measured; }
      }
      const needW = (bm.sig === sig && bm.needW) ? bm.needW : deterministicW;
      bm.avail = avail;
      const overflow = needW > avail;
      if (overflow !== this.headerOverflowing) {
        this.headerOverflowing = overflow;
        if (!overflow) this.$nextTick(() => this.recalcHeaderWorkersFit());
      }
    },
    // ---- Nastavení webového rozhraní: ukládají se na Manager (stejná ve všech prohlížečích a na všech PC).
    // localStorage slouží jen jako rychlá mezipaměť pro první vykreslení před načtením stavu z Manageru.
    saveUiPref(key, value) {
      this._uiPrefTs = this._uiPrefTs || {};
      this._uiPrefTs[key] = Date.now();
      this.cacheUiPref(key, value);
      this.apiFetch('/api/v2/ui_prefs', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ prefs: { [key]: value } }) })
        .then(r => { if (r && r.ok && this.activeTab === 'settings') this.markSaved(); }).catch(() => {});
    },
    // Nastavení (2.16.0-dev.18, R12): přepínače, výběry a čísla se ukládají hned – „✓ Uloženo“ se ukáže přímo u volby, které
    // se to týká (dřív hlášení v rohu, nebo vůbec nic). setTouched = poslední volba, na kterou uživatel sáhl.
    setTouched(ev) {
      const el = ev.target && ev.target.closest ? ev.target.closest('[role="switch"], select, input, textarea, button') : null;
      if (el && !el.classList.contains('hb-help-q')) { this._setEl = el; this._setElTs = Date.now(); }
    },
    markSaved() {
      const el = this._setEl;
      if (this.activeTab !== 'settings' || !el || !el.isConnected || Date.now() - (this._setElTs || 0) > 8000) return false;
      document.querySelectorAll('.hb-saved').forEach(x => x.remove());
      const b = document.createElement('div');
      b.className = 'hb-saved';
      b.setAttribute('role', 'status');
      b.innerHTML = `<span class="ico-box">${this.ico('check', 'w-3 h-3', 3)}</span>${this.escHtml(this.t('set_saved'))}`;
      document.body.appendChild(b);
      const bw = b.offsetWidth, bh = b.offsetHeight, vw = document.documentElement.clientWidth;
      let r = el.getBoundingClientRect(), x, y;
      const ttl = el.getAttribute('role') === 'switch' ? el.querySelector('.font-bold, .font-semibold') : null;
      if (ttl) {                                             // přepínač: hned za názvem volby
        const rg = document.createRange();
        rg.selectNodeContents(ttl);
        const rs = rg.getClientRects();
        r = rs.length ? rs[rs.length - 1] : ttl.getBoundingClientRect();
        x = r.right + 10; y = r.top + (r.height - bh) / 2;
        if (x + bw > vw - 8) { x = vw - 8 - bw; y = r.bottom + 2; }
      } else if (el.classList.contains('hb-choice')) { x = r.right - bw - 8; y = r.top + 8; }
      else if (el.closest('.hb-seg')) { r = el.closest('.hb-seg').getBoundingClientRect(); x = r.right + 8; y = r.top + (r.height - bh) / 2; if (x + bw > vw - 8) { x = r.right - bw; y = r.top - bh - 4; } }
      else { x = r.right - bw; y = r.top - bh - 3; }         // výběr, číslo: nad pravým koncem pole
      b.style.left = Math.max(8, x + window.scrollX) + 'px';
      b.style.top = (y + window.scrollY) + 'px';
      setTimeout(() => b.classList.add('is-out'), 1500);
      setTimeout(() => b.remove(), 1900);
      return true;
    },
    settingsBarSave() {
      // jedna lišta pro textová pole i kartu Síť a přístup (dřív měla vlastní tlačítko)
      if (this.settingsDirty) this.saveGlobalSettings();
      if (this.secNetDirty) this.securitySaveNetwork();
    },
    settingsBarDiscard() {
      if (this.settingsDirty) this.discardSettingsChanges();
      if (this.secNetDirty) this.secNetReset();
    },
    cacheUiPref(key, value) {
      const legacy = { workers_placement: 'hb_workers_placement', sidebar_side: 'hb_sidebar_side', card_dest: 'hb_card_dest', card_preset: 'hb_card_preset',
        card_tech: 'hb_card_tech', enable_pagination: 'hb_enable_pagination', show_eta: 'hb_show_eta', two_click: 'hb_two_click', changelog_seen: 'hb_changelog_seen' };
      try {
        if (legacy[key]) localStorage.setItem(legacy[key], String(value));
        else localStorage.setItem('hb_pref_' + key, JSON.stringify(value));
      } catch (e) {}
    },
    applyUiPrefs(p) {
      if (!p || typeof p !== 'object') return;
      const ts = this._uiPrefTs || {};
      const take = (k) => (k in p) && !(ts[k] && Date.now() - ts[k] < 8000);  // vlastní čerstvou změnu nepřepisovat starší odpovědí
      Object.keys(p).forEach(k => { if (take(k)) this.cacheUiPref(k, p[k]); });
      if (take('workers_placement') && this.workersPlacementMode !== p.workers_placement) {
        this.workersPlacementMode = p.workers_placement || 'auto';
        this.$nextTick(() => this.checkHeaderWorkersOverflow());
      }
      if (take('sidebar_side')) this.sidebarSide = p.sidebar_side === 'left' ? 'left' : 'right';
      if (take('page_width') && p.page_width !== this.pageWidth) this.applyPageWidth(p.page_width);
      if (take('theme')) this.uiTheme = UI_THEMES.includes(p.theme) ? p.theme : 'dark';
      if (take('logo_motion')) this.logoMotion = ['on', 'events', 'off'].includes(p.logo_motion) ? p.logo_motion : 'on';
      if (take('help_detailed')) this.helpDetailed = Boolean(p.help_detailed);
      if (take('set_advanced')) this.setAdvPref = Boolean(p.set_advanced);
      if (take('card_dest')) this.cardShowDestPath = Boolean(p.card_dest);
      if (take('card_preset')) this.cardShowPreset = Boolean(p.card_preset);
      if (take('card_tech')) this.cardShowTechBadges = Boolean(p.card_tech);
      if (take('queue_per_page') && Number(p.queue_per_page) > 0) {
        this.queuePerPagePref = Number(p.queue_per_page);
        if (this.enablePagination && this.perPage !== this.queuePerPagePref) { this.perPage = this.queuePerPagePref; this.queuePage = 1; }
      }
      if (take('history_per_page') && Number(p.history_per_page) > 0 && this.historyPerPage !== Number(p.history_per_page)) {
        this.historyPerPage = Number(p.history_per_page);
        this.historyPage = 1;
      }
      if (take('enable_pagination') && this.enablePagination !== Boolean(p.enable_pagination)) {
        this.enablePagination = Boolean(p.enable_pagination);
        this.perPage = this.enablePagination ? (this.queuePerPagePref || 50) : 10000;
        this.queuePage = 1;
      }
      if (take('show_eta')) this.showQueueEta = Boolean(p.show_eta);
      if (take('two_click')) this.requireTwoClickConfirm = Boolean(p.two_click);
      if (take('changelog_seen')) this.changelogSeenVersion = String(p.changelog_seen || '');
      if (take('log_sources') && Array.isArray(p.log_sources)) this.logSources = p.log_sources.slice();
      if (take('tips_seen') && Array.isArray(p.tips_seen)) this.tipsSeen = p.tips_seen.slice();
    },
    // Barevné téma (2.19.0-dev.2): dlaždice v Nastavení → Vzhled a v průvodci (hb-theme-pick)
    setTheme(id) {
      if (!UI_THEMES.includes(id)) return;
      if (this.themeOwn) { this.themeOwn = id; this.saveThemeOwn(); return; }
      this.uiTheme = id;
      this.saveUiPref('theme', id);
    },
    toggleThemeOwn() { this.themeOwn = this.themeOwn ? '' : this.uiTheme; this.saveThemeOwn(); },
    saveThemeOwn() { try { if (this.themeOwn) localStorage.setItem('hb_theme', this.themeOwn); else localStorage.removeItem('hb_theme'); } catch (e) { /* bez úložiště platí do zavření stránky */ } },
    applyTheme() {
      const el = document.documentElement, m = document.querySelector('meta[name="theme-color"]');
      el.setAttribute('data-theme', this.themeNow);
      const bar = getComputedStyle(el).getPropertyValue('--b-slate-950').trim();      // lišta prohlížeče v telefonu = horní pruh stránky
      if (m && bar) m.content = `rgb(${bar.split(' ').join(', ')})`;
    },
    saveWorkersPlacementMode() { this.saveUiPref('workers_placement', this.workersPlacementMode); this.$nextTick(() => this.checkHeaderWorkersOverflow()); },
    setSidebarSide(s) { this.sidebarSide = s; this.saveUiPref('sidebar_side', s); },
    setPageWidth(w) { this.applyPageWidth(w); this.saveUiPref('page_width', w); },
    applyPageWidth(w) {
      this.pageWidth = PAGE_WIDTHS.includes(w) ? w : 'normal';
      document.documentElement.setAttribute('data-width', this.pageWidth);
      this.$nextTick(() => this.checkHeaderWorkersOverflow());
    },
    saveCardDisplaySettings() {
      this.saveUiPref('card_dest', this.cardShowDestPath);
      this.saveUiPref('card_preset', this.cardShowPreset);
      this.saveUiPref('card_tech', this.cardShowTechBadges);
    },
    extractJobWorkerVersion(j) { return (j && j.worker_version) ? j.worker_version : ''; },
    formatBitrate(kbps) {
      const v = Number(kbps || 0);
      if (v <= 0) return '-';
      return v >= 1000 ? (v / 1000.0).toFixed(1) + ' Mb/s' : Math.round(v) + ' kb/s';
    },
    togglePaginationSetting() { this.saveUiPref('enable_pagination', this.enablePagination); this.perPage = this.enablePagination ? (this.queuePerPagePref || 50) : 10000; this.queuePage = 1; },
    saveQueueEtaSetting() { this.saveUiPref('show_eta', this.showQueueEta); },
    saveClickConfirmSetting() { this.saveUiPref('two_click', this.requireTwoClickConfirm); },
    videoProfileValues(kind) {
      // „Doporučeno“ = výchozí hodnoty Manageru (manager_core.AppState); „Přesně jako HandBrake“ = všechny úpravy navíc vypnuté
      // Technické údaje o převodu v MKV (write_encoding_tags) profily nemění – vlastní přepínač (rozhodnutí autora 8. 12.);
      // odstranění prokládání u Nových úloh (prep_interlace_auto) je součástí profilu (2.16.0-dev.4)
      // Sloučení DTS-HD MA (BETA) „Doporučeno“ nemění (jako Smart Pre-Mux), „Přesně jako HandBrake“ ho vypne (2.16.0-dev.5)
      const base = { burn_in_subs: 'respect', convert_ass_to_srt: false };
      if (kind === 'handbrake') return { ...base, dts_hd_mode: 'keep_both', auto_clean_empty_subs: false, auto_extract_forced_subs: false, lpcm_passthru: false, write_mkv_stats: false, audio_gap_fill: false, prep_interlace_auto: false, ineffective_action: 'none' };
      return { ...base, auto_clean_empty_subs: true, auto_extract_forced_subs: true, lpcm_passthru: true, write_mkv_stats: true, audio_gap_fill: true, prep_interlace_auto: true, ineffective_action: 'both' };
    },
    applyVideoProfile(kind, toastIt = false) {
      const s = this.state.settings;
      if (!s) return;
      Object.assign(s, this.videoProfileValues(kind));
      if (kind === 'handbrake') s.smart_premux = false;   // Smart Pre-Mux (BETA) je také úprava navíc; u „Doporučeno“ se nemění
      this.saveGlobalSettings(false);
      if (toastIt) this.toast(this.t(kind === 'handbrake' ? 'vid_profile_hb_applied' : 'vid_profile_rec_applied'), 'success');
    },
    toggleSmartPremux() {
      if (!this.anyWorkerCanPremux) { this.toast(this.t('toast_premux_req'), 'warn'); return; }
      this.state.settings.smart_premux = !this.state.settings.smart_premux;
      this.saveGlobalSettings();
    },
    async bulkUpdateWorkers(payloadObj, msgText) {
      this.pausePollingUntil = Date.now() + 1200;
      if (Array.isArray(this.state.workers)) {
        this.state.workers.forEach(w => { Object.keys(payloadObj).forEach(k => { w[k] = payloadObj[k]; }); });
      }
      const r = await this.apiFetch('/api/v2/workers/bulk_policy', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payloadObj) });
      if (r.ok) {
        const d = await r.json();
        if (d.smart_premux !== undefined && this.state.settings) this.state.settings.smart_premux = d.smart_premux;
        this.toast(msgText || this.t('toast_bulk_saved'));
        if (d.slots_4k_fixed > 0) this.toast(this.t('toast_bulk_slots_4k', d.slots_4k_fixed), 'warn');
      }
      this.pausePollingUntil = 0; this.fetchState(true);
    },
    async resetClusterAnalytics() {
      if (!this.confirmingResetStats) { this.confirmingResetStats = true; setTimeout(() => { this.confirmingResetStats = false; }, 4000); return; }
      this.confirmingResetStats = false;
      const r = await this.apiFetch('/api/v2/cluster/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'reset_analytics' }) });
      if (r && r.ok) {
        this.toast(this.t('toast_stats_reset'));
      } else {
        this.toast(this.t('toast_action_failed'), 'error');
      }
      this.fetchState(true);
    },
    handleHeaderNotificationClick(notif) {
      if (!notif) return;
      if (notif.action === 'open_security') this.switchTab('settings', 'security');
      else if (notif.action === 'open_workers_pending') { this.switchTab('workers'); this.secScrollTo('wkPendingCard'); }
      else if (notif.action === 'trigger_update') this.triggerClusterUpdate();
      else if (notif.action === 'open_onboarding') this.openOnboardingWizard(1);
      else if (notif.action === 'open_queue') this.switchTab('queue');
      else if (notif.action === 'open_disk_hold') { this.switchTab('queue'); this.filterStatus = 'WAITING_DISK'; }
      else if (notif.action === 'open_binaries') this.switchTab('settings', 'binaries');
      else if (notif.action === 'open_storage') { this.switchTab('settings', 'smb'); this.setAdvGo('nas_low'); }
    },
    openOnboardingWizard(step = 1) {
      const s = this.state.settings || {};
      this.ensureDlToken();
      const m = this.addWorkerModal;
      m.managerUrl = typeof window !== 'undefined' ? window.location.origin : 'http://192.168.1.100:8383';
      m.winInputsDir = s.win_default_inputs_dir || '';
      m.winOutputsDir = s.win_default_outputs_dir || '';
      m.smbUsername = s.smb_username || '';
      m.smbPassword = s.smb_password || '';
      m.linInputsDir = s.linux_default_inputs_dir || '/mnt/nas/inputs';
      m.linOutputsDir = s.linux_default_outputs_dir || '/mnt/nas/outputs';
      m.linTempDir = s.linux_default_temp_dir || '/mnt/nvme/hb_temp';
      this.onbSecWantEnable = !this.secInfo.enabled;
      this.onboardingStep = Number(step) || 1;
      this.showOnboardingModal = true;
    },
    async goToOnboardingStep(step) {
      const nextStep = Math.max(1, Math.min(4, Number(step) || 1));
      if (!this.addWorkerModal.managerUrl && typeof window !== 'undefined') {
        this.addWorkerModal.managerUrl = window.location.origin;
      }
      if (this.onboardingStep === 1 && nextStep !== 1) {
        if (!this.secInfo.enabled && this.onbSecWantEnable) {
          if (this.secForm.new1) {
            const ok = await this.securityEnable();
            if (!ok) return;
          } else {
            this.toast(this.t('onb_sec_need_pw_or_off'), 'warn');
            const el = typeof document !== 'undefined' ? document.getElementById('onb_sec_new1') : null;
            if (el) el.focus();
            return;
          }
        }
        const s = this.state.settings || {};
        this.addWorkerModal.winInputsDir = s.win_default_inputs_dir || '';
        this.addWorkerModal.winOutputsDir = s.win_default_outputs_dir || '';
        this.addWorkerModal.smbUsername = s.smb_username || '';
        this.addWorkerModal.smbPassword = s.smb_password || '';
        this.addWorkerModal.linInputsDir = s.linux_default_inputs_dir || '/mnt/nas/inputs';
        this.addWorkerModal.linOutputsDir = s.linux_default_outputs_dir || '/mnt/nas/outputs';
        this.saveGlobalSettings(false);
      } else if (this.onboardingStep === 3 && nextStep !== 3) {
        this.saveGlobalSettings(false);
      }
      this.onboardingStep = nextStep;
    },
    async skipOrFinishOnboarding() {
      this.showOnboardingModal = false;
      if (!this.state.settings) this.state.settings = {};
      this.state.settings.onboarding_done = true;
      await this.saveGlobalSettings(false);
    },
    cancelDeleteWorkerStatsConfirm() {
      this.confirmingDeleteWorkerStats = '';
      if (this._delStatsTimer) {
        clearTimeout(this._delStatsTimer);
        this._delStatsTimer = null;
      }
    },
    requestDeleteSelectedWorkerStats() {
      const list = this.statsWorkersList;
      if (!list.length) return;
      const target = list.find(x => x.worker_name === this.selectedStatsWorker) || list[0];
      if (!target) return;
      this.selectedStatsWorker = target.worker_name;
      if (this.confirmingDeleteWorkerStats !== target.worker_name) {
        this.confirmingDeleteWorkerStats = target.worker_name;
        if (this._delStatsTimer) clearTimeout(this._delStatsTimer);
        this._delStatsTimer = setTimeout(() => {
          if (this.confirmingDeleteWorkerStats === target.worker_name) {
            this.confirmingDeleteWorkerStats = '';
          }
        }, 4000);
        return;
      }
      this.cancelDeleteWorkerStatsConfirm();
      this.executeDeleteWorkerStats(target.worker_name);
    },
    async executeDeleteWorkerStats(workerName) {
      const wName = String(workerName || '').trim();
      if (!wName) return;
      const r = await this.apiFetch(`/api/stats/worker/${encodeURIComponent(wName)}`, { method: 'DELETE' });
      if (r.ok) {
        const d = await r.json().catch(() => ({}));
        if (d.analytics) this.state.analytics = d.analytics;
        const rem = this.statsWorkersList;
        this.selectedStatsWorker = rem.length ? rem[0].worker_name : '';
        this.toast(this.t('toast_wrk_stats_deleted', wName));
        this.fetchState(true);
      } else {
        this.toast(this.t('toast_mgr_unreachable'), 'warn');
      }
    },
    dismissTip(id) {
      if (!id || this.tipsSeen.includes(id)) return;
      this.tipsSeen = this.tipsSeen.concat([id]);
      this.saveUiPref('tips_seen', this.tipsSeen);
    },
    resetTips() {
      this.tipsSeen = [];
      this.saveUiPref('tips_seen', []);
      this.toast(this.t('toast_tips_reset'));
    },
    clearFilterChip(key) {
      if (key === 'status') { this.filterStatus = 'ALL'; this.queuePage = 1; return; }
      const map = { search: ['searchQuery', ''], preset: ['filterPreset', ''], worker: ['filterWorker', ''], version: ['filterVersion', ''],
        res: ['filterRes', ''], premux: ['filterPremux', ''], enc: ['filterEncDev', ''], net: ['filterNetFallback', false], ineffective: ['filterIneffective', false] };
      if (map[key]) { this[map[key][0]] = map[key][1]; this.resetFilterPages(); }
    },
    // Nabídka ⋯: duplicity hned, mazání historie vždy až na druhé kliknutí (nevratné)
    runMenuAction(act) {
      if (act === 'dups') { this.moreActionsOpen = false; this.openDuplicatesModal(); return; }
      if (this.confirmingMenuAction !== act) {
        this.confirmingMenuAction = act;
        clearTimeout(this._menuConfirmTimer);
        this._menuConfirmTimer = setTimeout(() => { this.confirmingMenuAction = ''; }, 4000);
        return;
      }
      this.confirmingMenuAction = '';
      this.moreActionsOpen = false;
      this.clusterAction(act);
    },
    closeMoreActions() { this.moreActionsOpen = false; this.confirmingMenuAction = ''; },
    toggleHistorySearch() {
      // Dokončené (2.16.0-dev.13): hledání a filtry pod ikonou lupy; s hledaným textem nebo filtrem se nezavře
      if (this.historySearchOpen && this.historyFilterCount > 0) { this.focusUnifiedSearch(); return; }
      this.historySearchOpen = !this.historySearchOpen;
      if (this.historySearchOpen) this.focusUnifiedSearch();
    },
    selDockClear() {
      if (this.selDockTab === 'queue') { this.selectedIds = []; this.confirmingBulkAction = ''; }
      else if (this.selDockTab === 'history') { this.selectedHistoryIds = []; this.confirmingHistoryDelSel = false; }
      else if (this.selDockTab === 'prep') this.prepSelClear();
    },
    prepToggleSearch() {
      // Nové úlohy (2.16.0-dev.13): hledání pod ikonou lupy; s textem zůstane otevřené (klik ho jen zaměří)
      if (this.prepSearchShown && (this.prepQ || '').trim()) { this.$nextTick(() => this.$refs.prepSearchInput?.focus()); return; }
      this.prepSearchOpen = !this.prepSearchOpen;
      if (this.prepSearchOpen) this.$nextTick(() => this.$refs.prepSearchInput?.focus());
    },
    logsToggleSearch() {
      if (this.logsSearchShown && (this.logsSearchQuery || '').trim()) { this.$nextTick(() => this.$refs.logsSearchInput?.focus()); return; }
      this.logsSearchOpen = !this.logsSearchOpen;
      if (this.logsSearchOpen) this.$nextTick(() => this.$refs.logsSearchInput?.focus());
    },
    prepSortPick(k) {
      // nabídka Řadit: jiný klíč = jeho výchozí směr, znovu stejný klíč = opačný směr (jako klik na záhlaví)
      this.prepSortBy(k, k !== this.prepSortKey);
      this.prepSortOpen = false;
    },
    onQueuePerPageChange() { this.queuePage = 1; this.queuePerPagePref = this.perPage; this.saveUiPref('queue_per_page', this.perPage); },
    onHistoryPerPageChange() { this.historyPage = 1; this.saveUiPref('history_per_page', this.historyPerPage); },
    toggleStatusFilter(st) { this.filterStatus = (this.filterStatus === st) ? 'ALL' : st; this.queuePage = 1; },
    toggleResFilter(r) { this.filterRes = (this.filterRes === r) ? '' : r; this.resetFilterPages(); },
    togglePremuxFilter(val) { this.filterPremux = (this.filterPremux === val) ? '' : val; this.resetFilterPages(); },
    toggleEncFilter(dev) { if (!dev) return; this.filterEncDev = (this.filterEncDev === dev) ? '' : dev; this.resetFilterPages(); },
    // Na čem úloha pojede (2.14): cpu / nvidia / intel / amd (mf, apple = hardware, který žádný worker HB Clusteru nemá).
    // Starší Manager pole enc_device neposílá -> CPU.
    jobEncDevice(j) {
      if (!j) return '';
      return j.enc_device || 'cpu';
    },
    jobMatchesEncDev(j, key) {
      const dev = this.jobEncDevice(j);
      if (!dev) return false;
      return key === 'gpu' ? HB_GPU_DEVICES.includes(dev) : dev === key;
    },
    encDevLabel(dev) {
      if (dev === 'gpu') return this.t('enc_filter_gpu');
      return HB_ENC_DEVICE_LABELS[dev] || dev || '';
    },
    jobEncTip(j) {
      return this.t('q_enc_tip', j?.enc_label || j?.video_encoder || this.encDevLabel(this.jobEncDevice(j)));
    },
    // Kodér bez závorky s knihovnou („H.265 10-bit (NVEnc)“ → „H.265 10-bit“) – kde převádí, říká štítek CPU / NVIDIA / Intel / AMD vedle
    jobEncShort(j) {
      return String(j?.enc_label || '').replace(/\s*\([^)]*\)\s*$/, '').trim();
    },
    // Úloha pro grafiku, kterou teď nikdo nepřevede (kodér chybí v hw_encoders_ready): proč a kdo by ji vzal.
    // null = je kdo ji převede; jinak štítek: kodér žádný worker neověřil (červeně), nebo ho umí worker, který teď nemůže
    // (spí – modrofialově jako na kartě workeru; čeká na aktualizaci – fialově jako štítek verze; offline, vypnutý příjem,
    // 0 slotů grafiky, kodér pozastavený – oranžově).
    jobEncWait(j) {
      const dev = this.jobEncDevice(j);
      if (!j || j.status !== 'WAITING' || !dev || dev === 'cpu') return null;
      const enc = j.enc_id || j.video_encoder;
      if ((this.state.hw_encoders_ready || []).includes(enc)) return null;
      const devLabel = this.encDevLabel(dev);
      const encLabel = j.enc_label || enc;
      const why = (w) => {
        if (!w.is_online) return this.workerStatusInfo(w).sleeping ? 'sleep' : 'offline';
        if (!w.is_enabled) return 'intake';
        if (this.gpuSlotsFor(w, dev) <= 0) return 'slots';
        const e = (w.gpu?.encoders || []).find(x => x.id === enc);
        if (e && Number(e.blocked_s || 0) > 0) return 'paused';
        if (this.workerWaitsForUpdate(w)) return Number(w.active_jobs_count || 0) > 0 ? 'update_busy' : 'updating';
        return 'other';
      };
      const able = (this.state.workers || []).filter(w => (w.hw_encoders || []).includes(enc))
        .map(w => ({ name: w.worker_name, why: why(w) }));
      if (!able.length) {
        return { text: this.t('q_enc_nobody', devLabel), tip: this.t('q_enc_nobody_tip', encLabel),
                 cls: 'bg-rose-950 border-rose-700 text-rose-200' };
      }
      const one = able.length === 1 ? able[0] : null;
      return {
        text: one ? this.t('q_enc_one_' + one.why, one.name) : this.t('q_enc_unavail', devLabel),
        tip: [this.t('q_enc_unavail_tip', encLabel), ...able.map(a => `• ${a.name}: ${this.t('q_enc_why_' + a.why)}`)].join('\n'),
        // spánek a čekání na aktualizaci plnou barvou – tmavě fialové splývaly se štítky „4K → 1080p“ a předvolby
        // (hlášení autora 2.14.0-dev.14)
        cls: one && one.why === 'sleep' ? 'bg-indigo-500 border-indigo-300 text-white'
          : (one && ['update_busy', 'updating'].includes(one.why) ? 'bg-sky-500 border-sky-300 text-slate-950' : 'bg-amber-950 border-amber-700 text-amber-200'),
      };
    },
    focusWorkerCard(workerName) {
      if (!workerName) return;
      this.hideWorkerBubbleTip();
      if (this._highlightWorkerTimer) clearTimeout(this._highlightWorkerTimer);
      this.highlightedWorker = workerName;
      this.switchTab('workers');
      this.$nextTick(() => {
        const cards = Array.from(document.querySelectorAll('[data-worker-card]'));
        const el = cards.find(c => c.dataset.workerCard === workerName);
        if (el && typeof el.scrollIntoView === 'function') {
          el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
      });
      this._highlightWorkerTimer = setTimeout(() => {
        if (this.highlightedWorker === workerName) this.highlightedWorker = '';
      }, 2600);
    },
    resetAllFilters() {
      this.searchQuery = '';
      this.filterStatus = 'ALL';
      this.filterPreset = '';
      this.filterRes = '';
      this.filterWorker = '';
      this.filterVersion = '';
      this.filterPremux = '';
      this.filterEncDev = '';
      this.filterNetFallback = false;
      this.filterIneffective = false;
      this.resetFilterPages();
    },
    openFilteredInHistoryTab() {
      this.switchTab('history', null, true);
    },
    setHistorySortKey(k) {
      if (!k || this.historySortKey === k) return;
      this.historySortKey = k;
      this.historySortDir = (k === 'original_filename' || k === 'worker_name') ? 'asc' : 'desc';
    },
    sortHistoryBy(k) {
      if (this.historySortKey === k) this.historySortDir = (this.historySortDir === 'asc') ? 'desc' : 'asc';
      else { this.historySortKey = k; this.historySortDir = (k === 'original_filename' || k === 'worker_name') ? 'asc' : 'desc'; }
    },
    // ---------------------------------------------------------------- SYSTÉMOVÉ ÚLOHY VE FRONTĚ (2.16.0-dev.18)
    sysWorkerEta(name) {
      // za jak dlouho worker dokončí, co převádí (sekundy; 0 = nejde odhadnout)
      let m = 0;
      for (const j of (this.state.queue || [])) {
        if (j.worker_name !== name || !['IN_PROGRESS', 'STAGING', 'PREMUX', 'COPYING'].includes(j.status)) continue;
        const st = this.jobStep(j);
        if (!(j.eta_sec > 0) || (st && !st.last)) return 0;
        m = Math.max(m, this.jobEtaLive(j));
      }
      return m;
    },
    // Karta úlohy (2.16.0-dev.18, N7 a P17): nadpis = název výstupu bez přípony (u seriálu díl), pod ním zdroj
    jobTitle(j) {
      const n = String((j && (j.dest_filename || j.original_filename)) || '');
      return n.replace(/\.(mkv|mp4|m4v|webm)$/i, '') || '?';
    },
    jobTitleNo(j) {
      // titul disku („titul 3“) – u dílů z jednoho Blu-ray je jinak zdroj u všech stejný
      const p = (j && j.plan) || {};
      return (j && j.is_disc_source && p.title) ? this.t('job_src_title', p.title) : '';
    },
    // Stopy výsledku (N9): tentýž plán jako v Přípravě a v editoru (Job.hbc_plan), na kartě po jazycích
    planHas(j) { return Array.isArray(((j || {}).plan || {}).audio); },
    planRows(j) {
      // jedna položka na výslednou stopu: jazyk, co vznikne, z čeho a jak (pro detail úlohy i karty)
      const pl = (j || {}).plan || {};
      if (!Array.isArray(pl.audio)) return [];
      const nm = (x) => ({ 'DTS-HD': 'DTS-HD MA', 'BD LPCM': 'LPCM' }[x] || x || '?');
      const mix = { stereo: '2.0', '5point1': '5.1', mono: '1.0', '7point1': '7.1', '6point1': '6.1', dpl1: '2.0', dpl2: '2.0' };
      const set = this.state.settings || {};
      return pl.audio.map((a, i) => {
        if (this.prepDtsMerged(a.core)) return null;                      // jádro, které sloučení vynechá
        const ch = this.prepChLabel(a.ch);
        let lp = a.lpcm || '';
        if (lp === 'auto') lp = set.lpcm_passthru !== false ? 'keep' : (a.sib ? 'drop' : 'conv');
        if (lp === 'drop') return null;
        const src = [nm(a.src), ch].filter(Boolean).join(' ');
        const merged = this.prepDtsMerged(a.merged);
        let out; let how; let cod = nm(a.src); let och = ch;
        if (lp === 'keep') { out = ['LPCM', ch].filter(Boolean).join(' '); how = this.t('plan_how_lpcm'); cod = 'LPCM'; }
        else if (lp === 'conv') { out = '?'; how = this.t('prep_audio_lpcm_conv'); cod = ''; och = ''; }
        else if (a.copy) { out = src; how = merged ? this.t('plan_how_merged') : this.t('plan_how_copy'); }
        else { och = mix[a.mix] || (a.mix ? '' : ch); cod = a.enc; out = [a.enc, och, a.br || ''].filter(Boolean).join(' '); how = a.role === 'ac3' ? this.t('plan_how_ac3') : this.t('plan_how_conv'); }
        return { i, lang: a.lang || 'und', src, out, how, cod, och, kind: lp === 'keep' ? 'lpcm' : (a.copy ? (merged ? 'merged' : 'copy') : (a.role === 'ac3' ? 'ac3' : 'conv')) };
      }).filter(Boolean);
    },
    // Skutečné stopy hotového souboru (j.out – od workeru 2.16.0-dev.18) vedle plánu: ok = true / false, null = nejde ověřit
    // Příznaky stopy v hotovém souboru (2.17.0-dev.7): pro neslyšící, původní, komentář, popis pro nevidomé
    outTrackFlags(t) {
      return ['hearing_impaired', 'original', 'comment', 'visual_impaired'].filter(k => ((t || {}).fl || []).includes(k)).map(k => (k === 'hearing_impaired' ? 'SDH' : this.t('trk_fl_' + k)));
    },
    outTrackLabel(t) {
      const ch = { 1: '1.0', 2: '2.0', 6: '5.1', 7: '6.1', 8: '7.1' }[t.ch] || (t.ch ? t.ch + ' ch' : '');
      return [t.codec, ch, t.br && !/^(LPCM|FLAC|ALAC|DTS-HD MA|TrueHD)/.test(t.codec) ? t.br : ''].filter(Boolean).join(' ') + this.outTrackFlags(t).map(x => ' · ' + x).join('');
    },
    planChecked(j) {
      const rows = this.planRows(j);
      const all = Array.isArray(((j || {}).out || {}).audio) ? j.out.audio : null;
      const real = all && all.filter(t => !t.gap);          // AC3 přidané kvůli začátku zvuku nejsou odchylka od plánu
      if (!real) return rows.map(r => ({ ...r, real: '', ok: null }));
      const fam = (s) => { const n = String(s || '').toLowerCase().replace(/[^a-z0-9]/g, ''); return ['truehd', 'dtshd', 'dts', 'eac3', 'ac3', 'aac', 'flac', 'opus', 'mp3', 'mp2', 'vorbis', 'pcm'].find(f => n.includes(f)) || n; };
      const chn = { '1.0': 1, '2.0': 2, '5.1': 6, '6.1': 7, '7.1': 8 };
      const out = rows.map((r, i) => {
        const t = real[i];
        if (!t) return { ...r, real: this.t('plan_real_missing'), ok: false };
        const okC = !r.cod || fam(t.codec) === fam(r.cod);
        const okCh = !chn[r.och] || !t.ch || chn[r.och] === t.ch;
        const okL = t.lang === r.lang || t.lang === 'und' || r.lang === 'und';
        return { ...r, real: (okL ? '' : t.lang + ' ') + this.outTrackLabel(t), ok: okC && okCh && okL };
      });
      real.slice(rows.length).forEach((t, k) => out.push({ i: 'x' + k, lang: t.lang, src: '–', out: '–', how: this.t('plan_real_extra'), kind: 'extra', real: this.outTrackLabel(t), ok: false }));
      all.filter(t => t.gap).forEach((t, k) => out.push({ i: 'g' + k, lang: t.lang, src: '–', out: '–', how: this.t('plan_how_gap'), kind: 'gap', real: this.outTrackLabel(t), ok: true }));
      return out;
    },
    planDiffers(j) { return this.planHas(j) && this.planChecked(j).some(r => r.ok === false); },
    // Karta úlohy a Dokončené: jen počet stop výsledku a nejlepší stopa, když je bezztrátová nebo prostorová (TrueHD Atmos,
    // DTS-HD MA, LPCM, FLAC…). Při několika jazycích a verzích zvuku by se výčet na kartu nevešel – celý je v popisku (planTip).
    planAudioSum(j) {
      if (!j) return null;
      const real = Array.isArray((j.out || {}).audio) ? j.out.audio : null;
      if (!real && !this.planHas(j)) return j.audio_count == null ? null : { n: Number(j.audio_count) || 0, best: '' };
      const cods = real ? real.map(t => t.codec) : this.planRows(j).map(r => r.cod);
      const top = [['TrueHD Atmos'], ['DTS-HD MA DTS:X', 'DTS:X'], ['TrueHD'], ['DTS-HD MA'], ['LPCM'], ['FLAC'], ['ALAC'], ['E-AC3 Atmos']]
        .find(([p]) => cods.some(c => String(c || '').startsWith(p)));
      return { n: cods.length, best: top ? (top[1] || top[0]) : '' };
    },
    planSubsSum(j) {
      if (!j) return null;
      const real = Array.isArray((j.out || {}).subs) && Array.isArray((j.out || {}).audio) ? j.out.subs : null;
      if (real) return { n: real.length };
      if (Array.isArray((j.plan || {}).subs)) return { n: j.plan.subs.length };
      return j.subs_count == null ? null : { n: Number(j.subs_count) || 0 };
    },
    // Popisek se stopami (najetí myší, na dotyku klepnutí): jazyk, co vznikne a z čeho; u hotové úlohy i co v souboru opravdu je.
    // k: a = zvuk, s = titulky, d = obojí (štítek „Liší se od plánu“)
    planTip(j, k) {
      const has = this.planHas(j);
      const rows = has ? this.planTable(j).filter(r => (k === 'd' ? r.k !== 'v' && !(r.k === 'pic' && r.ok) : r.k[0] === k)) : [];
      const n = k === 'd' ? 0 : ((k === 'a' ? this.planAudioSum(j) : this.planSubsSum(j)) || {}).n || 0;
      return {
        head: k === 'd' ? this.t('plan_differs') : this.t(k === 'a' ? 'plan_tip_audio' : 'plan_tip_subs', n),
        rows: rows.map(r => {
          const sub = r.k[0] === 's';
          const how = r.kind === 'ac3' ? this.t('plan_tip_ac3_from', r.src) : (r.kind === 'conv' ? this.t('plan_tip_conv_from', r.src)
            : (sub && r.how === this.t('plan_how_copy') ? '' : r.how));
          const real = r.ok === false && r.real ? this.t('plan_real_is', r.real) : '';
          return { lang: r.lang, out: r.out, how: [real && r.kind !== 'extra' ? '' : how, real].filter(Boolean).join(' · '), ok: r.ok };
        }),
        note: !has ? this.t('plan_tip_unknown') : (!rows.length ? this.t(k === 's' ? 'plan_no_subs' : 'plan_tip_unknown') : '')
      };
    },
    // Obraz (2.16.0-dev.29): stejný text jako picture_label workeru – „Dolby Vision 8.1 · HDR10 · HDR10+ · 10 bit“
    picLabel(x) {
      if (!x) return '';
      const dv = String(x.dv || '');
      const base5 = /^(5|10)\.0$/.test(dv);
      const parts = [];
      if (dv) parts.push('Dolby Vision ' + dv.replace(/\.0$/, ''));
      if (x.t === 'pq' && !base5) parts.push(x.md || !dv ? 'HDR10' : 'PQ');
      else if (x.t === 'hlg') parts.push('HLG');
      else if (x.t === 'sdr') parts.push('SDR');
      if (x.h10p) parts.push('HDR10+');
      if (x.b) parts.push(x.b + ' bit');
      return parts.join(' · ');
    },
    // Řádek „Obraz“ v detailu: zdroj → co HandBrake slíbil → co je v souboru; null = worker obraz nekontroloval (≤ dev.28)
    planPicRow(j) {
      const v = ((j || {}).out || {}).video;
      if (!v || !v.out) return null;
      const why = v.why || {};
      const name = { dv: 'Dolby Vision', h10p: 'HDR10+' };
      const how = Object.keys(name).filter(k => why[k]).map(k => this.t('plan_pic_' + why[k], name[k]));
      const warn = (v.warn || []).filter(w => !/_(enc|meta|lib|disc)$/.test(w) && w !== '8bit');   // jen to, co v souboru chybí proti slibu
      const s0 = v.src || {};
      const hdrSrc = s0.t === 'pq' || s0.t === 'hlg' || !!s0.dv || !!s0.h10p;   // SDR zdroj: „beze změny“, ne „zachovat HDR“ (2.16.0-dev.30)
      return { k: 'pic', ico: 'eye', lang: this.t('insp_pic'), src: this.picLabel(v.src) || '?', how: how.join(' · ') || this.t(hdrSrc ? 'plan_pic_keep' : 'plan_pic_same'),
        out: this.picLabel(v.exp) || '?', real: this.picLabel(v.out), ok: !warn.length };
    },
    // Detail úlohy (2.16.0-dev.18, N9): řádky „Co vznikne / Co vzniklo“ – obraz, zvuk, titulky
    planTable(j) {
      if (!j) return [];
      const rows = [];
      const done = j.status === 'COMPLETED';
      const br = (v) => (Number(v) > 0 ? this.formatBitrate(v) : '');
      rows.push({ k: 'v', ico: 'film', lang: '', src: [j.res_in, this.hasValidInputBitrate(j) ? br(j.v_bitrate_in_kbps) : ''].filter(Boolean).join(' · '),
        how: [(j.enc_quality || 'RF') + ' ' + (j.video_rf ?? '?'), j.video_preset].filter(Boolean).join(' · '),
        out: [this.jobEncShort(j) || j.video_encoder, j.res_out].filter(Boolean).join(' · '), real: done ? br(j.v_bitrate_out_kbps) : '', ok: done && j.v_bitrate_out_kbps > 0 ? true : null });
      const pic = done ? this.planPicRow(j) : null;
      if (pic) rows.push(pic);
      this.planChecked(j).forEach(r => rows.push({ k: 'a' + r.i, ico: 'audio', kind: r.kind, lang: r.lang, src: r.src, how: r.how, out: r.out, real: r.real, ok: r.ok }));
      const rs = Array.isArray((j.out || {}).subs);
      const fl = (x) => [x.forced ? this.t('prep_sub_forced') : '', x.sdh ? 'SDH' : '', x.burn ? this.t('prep_sub_burn') : ''].filter(Boolean).join(' ');
      this.planSubPairs(j).forEach(({ p, t }, i) => {
        rows.push({ k: 's' + i, ico: 'subs', lang: p ? (p.lang === 'fas' ? this.t('prep_sub_fas') : p.lang || 'und') : (t && t.lang) || '', src: p ? this.t('plan_sub_src') : '–', how: p ? (p.burn ? this.t('prep_sub_burn') : this.t('plan_how_copy')) : this.t('plan_sub_added'),
          out: p ? (fl(p) || this.t('plan_sub_full')) : '–', real: t ? [t.codec, t.forced ? this.t('prep_sub_forced') : ''].filter(Boolean).join(' ') + this.outTrackFlags(t).map(x => ' · ' + x).join('') : (rs && !(p && p.burn) ? this.t('plan_sub_none') : ''), ok: t ? true : null });
      });
      return rows;
    },
    // Titulky plánu a hotového souboru vedle sebe (2.16.0-dev.25) – podle jazyka a „vynucené“, ne podle pořadí: přidaná kopie
    // jen s vynucenými stojí před svou celou stopou, prázdné stopy v souboru nejsou a vypálené také ne
    planSubPairs(j) {
      const plan = ((j.plan || {}).subs) || [];
      const rs = Array.isArray((j.out || {}).subs) ? j.out.subs : null;
      if (!rs) return plan.map(p => ({ p, t: null }));
      const isF = (t) => !!t.forced || /\bforced\b|vynucen/i.test(t.title || '');     // do dev.24 příznak v souboru nebyl, jen název
      const flags = rs.some(isF);
      const same = (p, t) => !p.burn && (p.lang === t.lang || p.lang === 'fas' || [p.lang, t.lang].includes('und')) && (!flags || !!p.forced === isF(t));
      const S = Array.from({ length: plan.length + 1 }, () => Array(rs.length + 1).fill(0));     // nejdelší společné pořadí
      for (let a = plan.length - 1; a >= 0; a--) for (let b = rs.length - 1; b >= 0; b--) S[a][b] = same(plan[a], rs[b]) ? Math.max(1 + S[a + 1][b + 1], S[a + 1][b], S[a][b + 1]) : Math.max(S[a + 1][b], S[a][b + 1]);
      const out = [];
      let a = 0, b = 0;
      while (a < plan.length || b < rs.length) {
        const p = plan[a], t = rs[b];
        if (!t || (p && S[a + 1][b] === S[a][b] && (p.burn || p.forced || !same(p, t)))) { out.push({ p, t: null }); a++; }
        else if (!p || !same(p, t) || 1 + S[a + 1][b + 1] < S[a][b]) { out.push({ p: null, t }); b++; }
        else { out.push({ p, t }); a++; b++; }
      }
      return out;
    },
    getTechBadges(j) {
      if (j.video_encoder) {
        const arr = [j.video_encoder];
        if (j.video_rf !== undefined && j.video_rf !== null) arr.push(`${j.enc_quality || 'RF'} ${j.video_rf}`);
        if (j.video_preset) arr.push(j.video_preset);
        return arr;          // stopy výsledku mají vlastní štítky s počtem (2.16.0-dev.18, N9 – planAudioSum)
      }
      if (j.encoder_summary) return j.encoder_summary.split('|').map(s => s.trim()).filter(Boolean);
      return [];
    },
    toast(msg, type = 'info') {
      const id = Date.now() + Math.random();
      this.toasts.push({ id, msg, type });
      // filter místo splice(findIndex) – splice(-1, 1) by smazal cizí (poslední) toast
      setTimeout(() => { this.toasts = this.toasts.filter(x => x.id !== id); }, type === 'error' ? 6000 : 3500);
    },
    // Vlastní popisky (tooltips) v barvách aplikace místo systémových: atribut title se při najetí myší převede na data-hb-tip
    // (systémový popisek se tak neukáže) a zobrazí se jeden společný panel #hb-tip. Funguje pro všechny existující title
    // i pro ty, které Vue později změní (MutationObserver). Volitelně data-hb-tip-tone = idle | run | warn | err (barva proužku).
    initHbTooltips() {
      if (this._hbTipInit) return;
      this._hbTipInit = true;
      const tip = document.createElement('div');
      tip.id = 'hb-tip';
      tip.setAttribute('role', 'tooltip');
      document.body.appendChild(tip);
      let cur = null; let timer = null;
      const convert = (el) => {
        const t = el.getAttribute && el.getAttribute('title');
        if (!t) return;
        el.setAttribute('data-hb-tip', t);
        el.removeAttribute('title');
        if (!el.hasAttribute('aria-label') && !(el.textContent || '').trim()) el.setAttribute('aria-label', t);
        else if (!el.hasAttribute('aria-description')) el.setAttribute('aria-description', t);
      };
      const place = (el) => {
        const r = el.getBoundingClientRect();
        const tw = tip.offsetWidth; const th = tip.offsetHeight;
        let x = r.left + r.width / 2 - tw / 2;
        x = Math.max(8, Math.min(x, window.innerWidth - tw - 8));
        let y = r.bottom + 8;
        if (y + th > window.innerHeight - 8) y = r.top - th - 8;
        tip.style.left = Math.round(x) + 'px';
        tip.style.top = Math.round(Math.max(8, y)) + 'px';
      };
      const hide = () => { clearTimeout(timer); tip.classList.remove('show'); cur = null; };
      // 2.15.0-dev.15: popisek, který jen opakuje text celý vidět v prvku, se neukáže – jen když je text opravdu zkrácený
      // („…“, line-clamp, oříznutý rodičem). Popisky s něčím navíc (celá cesta, Zdroj / Cíl, ikony bez textu) beze změny.
      const norm = (v) => String(v || '').replace(/\s+/g, ' ').trim();
      const cut = (n) => {
        if (!n || !n.clientWidth) return false;
        if (n.scrollWidth > n.clientWidth + 1) return getComputedStyle(n).overflowX !== 'visible';
        if (n.scrollHeight > n.clientHeight + 2) return getComputedStyle(n).overflowY !== 'visible';
        return false;
      };
      const clipped = (el) => {
        if (cut(el) || Array.from(el.querySelectorAll('*')).slice(0, 40).some(cut)) return true;
        for (let p = el.parentElement, i = 0; p && i < 3; p = p.parentElement, i++) if (cut(p)) return true;
        return false;
      };
      const repeatsVisible = (el, txt) => {
        const t = norm(txt);
        return !!t && norm(el.innerText || el.textContent).includes(t) && !clipped(el);
      };
      // Bohatý popisek (2.16.0-dev.18): prvek [data-hb-tip-rich] nese funkci hbTip() → { head, rows: [{ lang, out, how, ok }], note }
      // – stopy úlohy (planTip). Obsah se skládá až při zobrazení; jen text (textContent), žádné HTML z dat.
      const richOf = (el) => (el && el.hasAttribute && el.hasAttribute('data-hb-tip-rich') && typeof el.hbTip === 'function') ? el.hbTip() : null;
      const node = (tag, cls, txt) => { const n = document.createElement(tag); n.className = cls; if (txt != null) n.textContent = txt; return n; };
      const fillRich = (c) => {
        tip.textContent = '';
        if (c.head) tip.appendChild(node('div', 'hb-tip-h', c.head));
        if (c.rows.length) {
          const g = node('div', 'hb-tip-g');
          c.rows.forEach(r => g.append(node('b', 'hb-tip-l', r.lang || ''), node('span', 'hb-tip-o', r.out),
            node('span', 'hb-tip-d' + (r.ok === false ? ' is-warn' : ''), r.how), node('span', 'hb-tip-ok', r.ok === true ? '✓' : (r.ok === false ? '!' : ''))));
          tip.appendChild(g);
        }
        if (c.note) tip.appendChild(node('div', 'hb-tip-n', c.note));
        (c.items || []).forEach(i => { const p = node('div', 'hb-tip-i'); p.append(node('b', '', i[0]), document.createTextNode(' – ' + i[1])); tip.appendChild(p); });
      };
      const show = (el) => {
        if (!el.isConnected) return;
        const rich = richOf(el);
        if (rich) {
          fillRich(rich);
          tip.className = 'is-rich ' + (rich.help ? 'is-help ' : '') + 'tone-' + (rich.rows.some(r => r.ok === false) ? 'warn' : 'brand');
          place(el);
          requestAnimationFrame(() => { if (cur === el) tip.classList.add('show'); });
          return;
        }
        const txt = el.getAttribute('data-hb-tip') || '';
        if (!txt) return;
        if (repeatsVisible(el, txt)) { tip.classList.remove('show'); return; }
        tip.textContent = txt;
        tip.className = 'tone-' + (el.getAttribute('data-hb-tip-tone') || 'brand');
        place(el);
        requestAnimationFrame(() => { if (cur === el) tip.classList.add('show'); });
      };
      document.addEventListener('pointerover', (e) => {
        if (e.pointerType && e.pointerType !== 'mouse') return;
        const el = e.target && e.target.closest ? e.target.closest('[title],[data-hb-tip],[data-hb-tip-rich]') : null;
        if (!el) { if (cur) hide(); return; }
        convert(el);
        if (el === cur) return;
        hide();
        if (!el.getAttribute('data-hb-tip') && !el.hasAttribute('data-hb-tip-rich')) return;
        cur = el;
        timer = setTimeout(() => { if (cur === el) show(el); }, 350);
      }, true);
      document.addEventListener('pointerout', (e) => {
        if (!cur) return;
        const to = e.relatedTarget;
        if (to && cur.contains(to)) return;
        hide();
      }, true);
      let downOn = null;                                  // popisek vidět při stisku → klepnutí na tentýž prvek ho jen schová
      let touch = false;                                  // poslední stisk byl prstem (nebo perem)
      const visible = () => (tip.classList.contains('show') ? cur : null);
      document.addEventListener('pointerdown', (e) => { downOn = visible(); touch = Boolean(e.pointerType) && e.pointerType !== 'mouse'; hide(); }, true);
      // 2.20.0-dev.2: na dotykové obrazovce ukáže klepnutí i obyčejný popisek údaje (cursor-help), který sám nic nedělá
      const tapTip = (t) => {
        const el = t && t.closest ? t.closest('.cursor-help[title],.cursor-help[data-hb-tip]') : null;
        if (!el || el.matches('button,a,input,select,textarea,summary,[role="switch"]')) return null;
        const inner = t.closest('button,a,input,select,textarea,summary,[role="switch"]');
        return inner && el.contains(inner) ? null : el;
      };
      document.addEventListener('click', (e) => {
        let el = e.target && e.target.closest ? e.target.closest('[data-hb-tip-rich]') : null;
        if (!el && touch && (el = tapTip(e.target))) { convert(el); e.stopPropagation(); e.preventDefault(); }
        if (!el) return;
        const was = e.detail === 0 ? visible() : downOn;  // detail 0 = klávesnice (bez stisku ukazatele)
        downOn = null;
        hide();
        if (was === el) return;
        cur = el;
        show(el);
      }, true);
      document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && visible()) hide(); }, true);
      window.addEventListener('scroll', hide, true);
      window.addEventListener('blur', hide);
      try {
        new MutationObserver((muts) => {
          for (const m of muts) {
            const el = m.target;
            if (!el.getAttribute || !el.getAttribute('title')) continue;
            convert(el);
            if (el === cur && tip.classList.contains('show')) show(el);   // text se změnil během zobrazení (např. stav v logu)
          }
        }).observe(document.body, { attributes: true, attributeFilter: ['title'], subtree: true });
      } catch (e) {}
    },
    // Krátká jednorázová animace loga: cycle = rozeslání do rohů, hub = pulz středu, nodes = postupně bliknou rohy,
    // flow = tečky z rohů do středu, pins = postupně se rozsvítí nožičky čipu.
    playLogoFx(kind) {
      if (this.logoMotion === 'off' || !kind) return;
      clearTimeout(this._logoFxTimer);
      this.logoFx = '';
      this.$nextTick(() => {
        requestAnimationFrame(() => {
          this.logoFx = kind;
          this._logoFxTimer = setTimeout(() => { this.logoFx = ''; }, 2400);
        });
      });
    },
    // Najetí myší: střed pulzne a rohy se postupně rozsvítí a ZŮSTANOU svítit – z loga Manageru se stane logo HB Cluster.
    // Po odjetí myší se rohy zase plynule zhasnou.
    logoHover() {
      this.logoHovered = true;
    },
    logoLeave() {
      this.logoHovered = false;
    },
    saveLogoMotion() {
      if (!['on', 'events', 'off'].includes(this.logoMotion)) this.logoMotion = 'on';
      this.saveUiPref('logo_motion', this.logoMotion);
      if (this.logoMotion !== 'off') this.playLogoFx('cycle');
    },
    // ---------------------------------------------------------------- NOVÉ ÚLOHY (2.16, BETA): načtení zdrojů z Inputs
    async prepFetch(force = false) {
      if (this._prepFetching) return;
      this._prepFetching = true;
      try {
        const since = (!force && this.prep.loaded) ? this.prep.ver : 0;
        const r = await this.apiFetch('/api/v2/prep/sources' + (since ? ('?since=' + since) : ''), { cache: 'no-store' });
        if (!r.ok) return;
        const d = await r.json().catch(() => null);
        if (!d || !d.ok) return;
        this.prep.live = d.live || {};
        this.prep.grain = d.grain || {};
        this.prep.roles = d.roles || {};
        this.prep.size = d.size || {};
        this.prep.grainEps = d.grain_eps || 4;
        this.prep.engine = d.engine || {};
        if (d.task) this.prepTaskSync(d.task);
        if (d.drafts) this.prep.drafts = d.drafts;
        if (!d.unchanged) {
          this.prep.items = Array.isArray(d.items) ? d.items : [];
          this.prep.ver = d.ver || 0;
          this.prep.hbVersion = d.hb_version || '';
          this.prep.hbPending = Boolean(d.hb_pending);
          this.prep.clusterHbVersion = d.cluster_hb_version || '';
          this.prep.inputsOk = d.inputs_ok !== false;
          this.prep.limits = d.limits || {};
          const ids = new Set(this.prep.items.map(x => x.id));
          this.prepSel = this.prepSel.filter(i => ids.has(i));
          const dids = new Set(this.prep.items.flatMap(x => (x.jobs || []).map(j => j.draft)));
          this.prepSelJobs = this.prepSelJobs.filter(d => dids.has(d));
          if (!this.presets.loaded && !this._prepPresetsAsked) { this._prepPresetsAsked = true; this.presetsLoad(); }
          if (this.prepDetail.open && this.prepDetail.id) this.prepLoadDetail(this.prepDetail.id);
        }
        this.prep.loaded = true;
      } finally {
        this._prepFetching = false;
      }
    },
    prepSchedule() {
      // na záložce každých 1,5 s (načítá se) / 6 s; mimo ni jen dokud se něco načítá (číslo u záložky), pak konec
      clearTimeout(this._prepTimer);
      const onTab = this.activeTab === 'prep';
      if (!onTab && this.prepActiveCount === 0) return;
      this._prepTimer = setTimeout(async () => {
        if (!document.hidden) await this.prepFetch(false);
        this.prepSchedule();
      }, onTab ? (this.prepActiveCount > 0 ? 1500 : this.prepBusy.size ? 2000 : 6000) : 5000);
    },
    async prepOpenPicker() {
      const p = this.prepPicker;
      p.open = true;
      p.sel = [];
      p.error = '';
      p.filter = 'all';
      p.added = 0;
      // poslední složka a řazení si okno pamatuje i po obnovení stránky (výchozí řazení: nejnovější nahoře)
      try {
        if (!p.rel) p.rel = localStorage.getItem('hb_prep_picker_last') || '';
        const s = String(localStorage.getItem('hb_prep_picker_sort') || '').split(':');
        if (this.prepPickCols.some(c => c.k === s[0]) && s[1]) { p.sort = s[0]; p.dir = s[1] === 'asc' ? 'asc' : 'desc'; }
        p.keep = localStorage.getItem('hb_prep_picker_keep') !== '0';
      } catch (e) { /* jen pohodlí */ }
      this.pushModalHistory();
      await this.prepBrowse(p.rel || '', true);
    },
    // Složka, která mezitím zmizela, otevře nejbližší nadřazenou (2.16.0-dev.26) – dřív zůstalo okno viset na chybě a do
    // Inputs se nešlo dostat. opening = poslední složka při otevření okna: tam se o tom nic nepíše
    // 2.16.0-dev.31: čeká se až PREP_BROWSE_WAIT_S (NAS po delší nečinnosti probouzí disky – u autora 37 s, dřív po 20 s
    // „Akce se nepodařila“), během čekání kolečko se sekundami, cesta i O úroveň výš jdou kliknout (předchozí čekání se
    // zruší), po neúspěchu Zkusit znovu
    async prepBrowse(rel, opening = false) {
      const p = this.prepPicker;
      const no = this._prepBrowseNo = (this._prepBrowseNo || 0) + 1;
      try { this._prepBrowseCtl?.abort(); } catch (e) { /* předchozí požadavek už skončil */ }
      const ctl = this._prepBrowseCtl = new AbortController();
      const t0 = Date.now();
      clearInterval(this._prepBrowseTick);
      p.loading = true;
      p.error = '';
      p.retry = null;
      p.target = rel || '';
      p.elapsed = 0;
      this._prepBrowseTick = setInterval(() => { if (no === this._prepBrowseNo) p.elapsed = Math.floor((Date.now() - t0) / 1000); }, 1000);
      let timedOut = false;
      const tid = setTimeout(() => { timedOut = true; ctl.abort(); }, PREP_BROWSE_WAIT_S * 1000);
      const r = await this.apiFetch('/api/v2/prep/browse?nearest=1&path=' + encodeURIComponent(rel || ''), { cache: 'no-store', signal: ctl.signal });
      clearTimeout(tid);
      const d = await r.json().catch(() => ({}));
      if (no !== this._prepBrowseNo) return;                                     // mezitím kliknutí na jinou složku
      clearInterval(this._prepBrowseTick);
      if (opening && rel && r.status === 400) return this.prepBrowse('');        // poslední složka nejde otevřít vůbec
      p.loading = false;
      p.target = '';
      if (!r.ok || !d.ok) {                                                      // okno zůstane ve složce, kterou ukazuje
        p.error = timedOut ? this.t('prep_err_browse_slow', PREP_BROWSE_WAIT_S) : this.prepErrorText(d.detail || 'failed');
        p.retry = rel || '';
        return;
      }
      if (d.missing && !opening) p.error = this.t('prep_err_not_a_folder');
      p.rel = d.rel || '';
      p.q = '';
      try { localStorage.setItem('hb_prep_picker_last', p.rel); } catch (e) { /* jen pohodlí */ }
      p.parent = (d.parent === null || d.parent === undefined) ? null : d.parent;
      p.rootName = d.root_name || 'Inputs';
      p.dirs = d.dirs || [];
      p.files = d.files || [];
      p.hidden = d.hidden || 0;
      p.truncated = Boolean(d.truncated);
      this.prepPollFolders();
    },
    prepPollFolders() {
      // velikost a obsah složek počítá Manager na pozadí – ptát se, dokud nejsou spočítané (nejvýš ~3 min)
      const p = this.prepPicker;
      clearTimeout(this._prepFolderTimer);
      const token = (this._prepFolderToken || 0) + 1;
      this._prepFolderToken = token;
      let rounds = 0;
      const tick = async () => {
        if (!p.open || token !== this._prepFolderToken) return;
        const want = (p.dirs || []).filter(d => !d.sample && !d.fresh).map(d => d.rel);
        if (!want.length || ++rounds > 150) return;
        let d = null;
        try {
          const r = await this.apiFetch('/api/v2/prep/folders', {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rels: want.slice(0, 2000) })
          }, 30000);
          d = r.ok ? await r.json().catch(() => null) : null;
        } catch (e) { d = null; }
        if (!p.open || token !== this._prepFolderToken) return;
        const items = (d && d.items) || {};
        for (const x of p.dirs) {
          const it = items[x.rel];
          if (it) { x.info = it.info || x.info || null; x.fresh = Boolean(it.fresh); }
        }
        this._prepFolderTimer = setTimeout(tick, 1200);
      };
      this._prepFolderTimer = setTimeout(tick, 500);
    },
    prepDirSingle(d) {
      // složka s jediným zdrojem uvnitř (disk o úroveň níž, jedno ISO nebo jedno video – typicky stažený film)
      // a od 2.16.0-dev.23 i stažený díl seriálu (Show.S02E01.…/soubor.mkv)
      const i = d && d.info;
      if (!i || d.kind || d.sample || (i.series && Number(i.videos) !== 1)) return false;
      return (Number(i.n_discs || 0) + Number(i.isos || 0) + Number(i.videos || 0)) === 1;
    },
    prepDirClick(d) {
      if (d.sample) return;
      if (d.kind || this.prepDirSingle(d)) this.prepTogglePick(d.rel);
      else this.prepBrowse(d.rel);
    },
    prepSeasonsText(list) {
      const a = [...new Set((list || []).map(Number).filter(x => x > 0))].sort((x, y) => x - y);
      if (!a.length) return '';
      const pad = n => 'S' + String(n).padStart(2, '0');
      const parts = [];
      let i = 0;
      while (i < a.length) {
        let j = i;
        while (j + 1 < a.length && a[j + 1] === a[j] + 1) j++;
        parts.push(j > i ? `${pad(a[i])}–${pad(a[j])}` : pad(a[i]));
        i = j + 1;
      }
      return parts.slice(0, 4).join(', ') + (parts.length > 4 ? ', …' : '');
    },
    prepDirTags(d) {
      // štítky složky: disk (i o úroveň níž), ISO, kontejner videa, REMUX, seriál (se sériemi)
      const out = [];
      if (!d || d.sample) return out;
      const i = d.info || {};
      const neutral = 'bg-slate-800 border-slate-500 text-slate-100';
      const discName = k => (k === 'dvd' ? 'DVD' : 'Blu-ray');
      if (d.kind) {
        out.push({ k: 'disc', text: discName(d.kind), cls: neutral, tip: this.t('prep_picker_disc_tip') });
      } else if (Number(i.n_discs) === 1 && !i.videos && !i.isos) {
        const dd = (i.discs || [])[0] || {};
        out.push({ k: 'disc', text: discName(dd.kind) + ' · ' + this.t('prep_tag_inside'), cls: neutral, tip: this.t('prep_tag_inside_tip', dd.rel || '') });
      } else if (Number(i.n_discs) > 1) {
        const kinds = new Set((i.discs || []).map(x => x.kind));
        const label = kinds.size === 1 ? discName([...kinds][0]) : this.t('prep_tag_discs');
        out.push({ k: 'disc', text: `${label} ×${i.n_discs}`, cls: neutral, tip: (i.discs || []).map(x => x.rel).slice(0, 12).join('\n') });
      }
      if (Number(i.isos) > 0) out.push({ k: 'iso', text: Number(i.isos) > 1 ? `ISO ×${i.isos}` : 'ISO', cls: neutral, tip: i.iso_name || '' });
      if (Number(i.videos) > 0 && (!i.series || this.prepDirSingle(d))) {
        // 2.16.0-dev.31: počet u přípony jen jejích souborů (dřív všech videí – „MKV ×9“ u 8 MKV a 1 M2TS); druhá přípona
        // vedle, všechny v popisku. Starší záznam bez ext_n (do přepočtu) = dřívější tvar
        const exts = (i.ext || []).map(x => String(x || '').toUpperCase()).filter(Boolean);
        const ns = Array.isArray(i.ext_n) && i.ext_n.length === (i.ext || []).length ? i.ext_n.map(Number) : null;
        const one = (k) => exts[k] + ((ns ? ns[k] : Number(i.videos)) > 1 ? ` ×${ns ? ns[k] : i.videos}` : '');
        if (exts.length) {
          const text = ns ? [one(0)].concat(exts.length > 1 ? [one(1)] : []).join(' · ') + (exts.length > 2 ? ' · …' : '') : one(0);
          const all = ns ? exts.map((x, k) => `${x} ×${ns[k]}`).join(', ') : '';
          const big = i.biggest ? `${i.biggest.name} (${this.prepFmtSize(i.biggest.size)})` : '';
          out.push({ k: 'ext', text, cls: 'bg-sky-950/60 border-sky-700/70 text-sky-200', tip: [all, big].filter(Boolean).join('\n') });
        }
      }
      if (i.remux || d.remux) out.push({ k: 'remux', text: 'REMUX', cls: 'bg-amber-950/60 border-amber-600/70 text-amber-200', tip: this.t('prep_tag_remux_tip') });
      const ser = i.series || ((d.seasons || []).length ? { seasons: d.seasons, episodes: 0 } : null);
      if (ser) {
        const st = this.prepSeasonsText(ser.seasons);
        const eps = Number(ser.episodes || 0);
        out.push({ k: 'series', text: this.t('prep_tag_series') + (st ? ' · ' + st : ''), cls: 'bg-slate-800 border-slate-500 text-slate-100',
                   tip: eps ? this.t('prep_tag_series_tip', eps) : this.t('prep_tag_series') });
      }
      return out;
    },
    prepDirSize(d) {
      const i = d && d.info;
      if (!i) return d && !d.sample ? '…' : '';
      return this.prepFmtSize(i.size) + (i.truncated ? '+' : '') || '0 MB';
    },
    prepBitrateText(row) {
      const b = Number(row?.info?.bitrate || 0);
      if (b <= 0) return '';
      return '≈ ' + (b / 1e6).toFixed(b >= 1e7 ? 0 : 1) + ' Mb/s';
    },
    prepBitrateTip(row) {
      const i = row?.info || {};
      const parts = [];
      if (i.bitrate) parts.push(this.t('prep_bitrate_total', (Number(i.bitrate) / 1e6).toFixed(1)));
      if (i.vbitrate) parts.push(this.t('prep_bitrate_video', (Number(i.vbitrate) / 1e6).toFixed(1)));
      return parts.join(' · ');
    },
    prepTogglePick(rel) {
      const s = this.prepPicker.sel;
      const i = s.indexOf(rel);
      if (i >= 0) s.splice(i, 1);
      else s.push(rel);
    },
    async prepAddPaths(paths) {
      const p = this.prepPicker;
      if (p.adding) return;
      p.adding = true;
      try {
        // Manager bere nejvýš 500 cest najednou
        let added = 0, existing = 0;
        for (let i = 0; i < (paths || []).length; i += 500) {
          const r = await this.apiFetch('/api/v2/prep/add', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ paths: paths.slice(i, i + 500), recursive: Boolean(p.recursive) })
          }, 180000);
          const d = await r.json().catch(() => ({}));
          if (!r.ok || !d.ok) { this.toast(this.t('toast_prep_failed'), 'error'); return; }
          added += Number(d.added || 0);
          existing += Number(d.existing || 0);
        }
        if (!added && !existing) { this.toast(this.t('toast_prep_nothing'), 'warn'); return; }
        // s oknem, které zůstává otevřené, je počet dole v okně – hláška by zakryla jeho tlačítka
        if (!p.keep || !added) this.toast(this.t('toast_prep_added', added, existing), 'info');
        const sent = new Set(paths);
        p.sel = p.sel.filter(x => !sent.has(x));
        p.last = null;
        p.added += added;
        // okno zůstane otevřené a přidané řádky se hned označí (2.19.0-dev.4), nebo se zavře jako dřív
        if (p.keep) this.prepPickMarks();
        else p.open = false;
        await this.prepFetch(true);
        this.prepSchedule();
      } finally {
        p.adding = false;
      }
    },
    async prepPickMarks() {
      // stav řádků po přidání: složku načte znovu na pozadí; hledání, řazení, výběr i místo v seznamu zůstanou
      const p = this.prepPicker, rel = p.rel, no = this._prepBrowseNo;
      const r = await this.apiFetch('/api/v2/prep/browse?path=' + encodeURIComponent(rel || ''), { cache: 'no-store' }, 60000);
      const d = r.ok ? await r.json().catch(() => null) : null;
      if (!d || !d.ok || !p.open || p.rel !== rel || no !== this._prepBrowseNo) return;
      const info = new Map((p.dirs || []).map(x => [x.rel, x]));
      p.dirs = (d.dirs || []).map(x => { const o = info.get(x.rel); return o && !x.fresh ? { ...x, info: x.info || o.info, fresh: o.fresh } : x; });
      p.files = d.files || [];
    },
    prepPickKeep(on) {
      this.prepPicker.keep = Boolean(on);
      try { localStorage.setItem('hb_prep_picker_keep', on ? '1' : '0'); } catch (e) { /* jen pohodlí */ }
    },
    presetNameOf(key) {
      const p = (this.presets.items || []).find(x => x.key === key);
      return p ? p.name : String(key || '').replace(/^(hbc|hb|user):/, '');
    },
    prepTaskSync(t) {
      // stav hromadné akce ze seznamu Přípravy: běží-li (třeba ji spustil jiný prohlížeč), lišta ukáže průběh hned
      if (!t) return;
      const mine = this._prepTaskWait && this._prepTaskWait.id === t.id;
      this.prepTask = { ...t };
      if (t.running && !mine) this.prepTaskShow = true;
      if (t.running && !this._prepTaskPoll) this.prepTaskWatch(700);
    },
    prepTaskWatch(ms) {
      // dotaz na průběh: hned po spuštění častěji (krátká akce skončí bez mihnutí lišty), pak každých 0,7 s
      clearTimeout(this._prepTaskPoll);
      this._prepTaskPoll = setTimeout(async () => {
        const r = await this.apiFetch('/api/v2/prep/task', { cache: 'no-store' }, 10000);
        const d = r.ok ? await r.json().catch(() => null) : null;
        const t = d && d.task;
        this._prepTaskPoll = null;
        if (!t) { this.prepTaskWatch(3000); return; }               // Manager se zrovna restartuje – zkusit za chvíli
        this.prepTask = { ...t };
        if (t.running) { this.prepTaskWatch(700); return; }
        const w = this._prepTaskWait;
        this._prepTaskWait = null;
        clearTimeout(this._prepTaskShowT);
        await this.prepFetchFresh();                               // lišta a řádky už s novými hodnotami
        this.prepTaskShow = false;
        if (w) w.resolve(w.id === t.id ? (t.result || { ok: false }) : null);
      }, ms == null ? 700 : ms);
    },
    async prepFetchFresh() {
      // seznam načtený až po konci akce (běžící načtení mohlo začít dřív a mít ještě staré hodnoty)
      for (let i = 0; i < 100 && this._prepFetching; i++) await new Promise(r => setTimeout(r, 50));
      await this.prepFetch(true);
    },
    async prepTaskRun(url, body, pending, errToast = true) {
      // 2.17.0-dev.4: hromadná akce běží na Manageru na pozadí – odpověď hned, průběh v liště výběru, výsledek po konci.
      // Dřív web po 30 s vzdal („Akce se nepodařila“), i když Manager práci dokončil.
      if (this._prepTaskWait) { this.toast(this.t('toast_prep_task_busy'), 'warn'); return null; }
      const r = await this.apiFetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...(body || {}), background: true }) }, 30000);
      const d = await r.json().catch(() => ({}));
      if (r.status === 409 && d.error === 'busy') {
        if (d.task) this.prepTaskSync(d.task);
        this.toast(this.t('toast_prep_task_busy'), 'warn');
        return null;
      }
      if (!r.ok || !d.ok || !d.task) {
        if (errToast) this.toast(this.t('toast_prep_failed'), 'error');
        return errToast ? null : (d.ok === false ? d : null);
      }
      this.prepTaskPending = pending || null;
      this.prepTask = { ...d.task };
      clearTimeout(this._prepTaskShowT);
      this._prepTaskShowT = setTimeout(() => { if (this.prepTask.running) this.prepTaskShow = true; }, 400);
      const res = await new Promise(resolve => { this._prepTaskWait = { id: d.task.id, resolve }; this.prepTaskWatch(150); });
      this.prepTaskPending = null;
      if (!res) { this.toast(this.t('toast_prep_task_lost'), 'error'); return null; }
      if (!res.ok && errToast) { this.toast(this.t('toast_prep_failed'), 'error'); return null; }
      return res;
    },
    async prepPost(url, body) {
      const r = await this.apiFetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }, 30000);
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) { this.toast(this.t('toast_prep_failed'), 'error'); return null; }
      if (url === '/api/v2/prep/settings') this.markSaved();           // Nastavení → Příprava: „✓ Uloženo“ u volby
      return d;
    },
    async prepRescan(ids) {
      const list = (ids || []).slice();
      if (!list.length) return;
      const d = await this.prepPost('/api/v2/prep/rescan', { ids: list });
      if (d) this.toast(this.t('toast_prep_rescan', d.count), 'info');
      await this.prepFetch(true);
      this.prepSchedule();
    },
    async prepCancel(all) {
      const d = await this.prepPost('/api/v2/prep/cancel', all ? { all: true } : { ids: this.prepSel.slice() });
      if (d) this.toast(this.t('toast_prep_cancelled', d.count), 'info');
      await this.prepFetch(true);
    },
    async prepRemove() {
      // dvojí potvrzení (zdroje zmizí jen ze seznamu, soubory v Inputs zůstanou)
      if (this.prepConfirm !== 'remove') {
        this.prepConfirm = 'remove';
        clearTimeout(this._prepConfirmTimer);
        this._prepConfirmTimer = setTimeout(() => { this.prepConfirm = ''; }, 4000);
        return;
      }
      this.prepConfirm = '';
      const ids = this.prepSel.slice(), drafts = this.prepSelLoose.slice();
      if (drafts.length) {                 // jednotlivě vybrané úlohy: zbytek filmu v seznamu zůstane (2.17.0-dev.13)
        const j = await this.prepPost('/api/v2/prep/drafts/remove', { ids: drafts });
        if (j) {
          this.toast(this.t('toast_prep_jobs_removed', j.count), 'info');
          this.prepSelJobs = this.prepSelJobs.filter(x => !drafts.includes(x));
        }
      }
      const d = ids.length ? await this.prepPost('/api/v2/prep/remove', { ids }) : null;
      if (d) {
        this.toast(this.t('toast_prep_removed', d.count), 'info');
        this.prepSel = [];
        if (this.prepDetail.open && ids.includes(this.prepDetail.id)) this.prepDetail.open = false;
      }
      await this.prepFetch(true);
    },
    async prepSetParallel(v) {
      const d = await this.prepPost('/api/v2/prep/settings', { parallel: Number(v) || 2 });
      if (d) {
        this.prep.engine = { ...this.prep.engine, parallel: d.parallel };
        if (this.state.settings) this.state.settings.prep_scan_parallel = d.parallel;   // Nastavení → Nové úlohy
        this._settingsSnapMerge({ prep_scan_parallel: d.parallel });
      }
    },
    prepToggleAll(on) {
      // jen viditelné řádky (s filtrem STAV nebo hledáním se skryté zdroje nevyberou ani neodvyberou)
      const ids = this.prepViewIds;
      const vis = new Set(ids);
      this.prepSel = on ? [...new Set([...this.prepSel, ...ids])] : this.prepSel.filter(i => !vis.has(i));
      if (!on) this.prepDropJobsOf(ids);
    },
    prepDropJobsOf(sourceIds) {
      // zrušený výběr zdroje zruší i jednotlivě vybrané úlohy toho zdroje (2.16.0-dev.15, Gemini R6 – dřív zůstaly)
      const ids = new Set(sourceIds || []);
      const drop = new Set();
      for (const r of (this.prep.items || [])) if (ids.has(r.id)) for (const j of r.jobs || []) drop.add(j.draft);
      if (drop.size) this.prepSelJobs = this.prepSelJobs.filter(d => !drop.has(d));
    },
    // Výběr v tabulce Přípravy a na kartách (2.16.0-dev.29): Shift + kliknutí dá celému úseku od posledního kliknutí stav
    // kliknutého řádku, jako ve Frontě a v Dokončených. Úsek jde v pořadí, jak ho tabulka ukazuje: film, hlavička série
    // a díly rozbalené série. Zavřená série v úseku = všechny její díly; u rozbalené se berou jen díly, které v úseku
    // opravdu jsou (hlavička celou sérii vybere, jen když se klikne přímo na ni).
    prepSelUnits() {
      const out = [];
      for (const e of this.prepRows) {
        if (e.type === 'show') { out.push({ key: 's:' + e.key, ids: e.rows.map(r => r.id), open: !this.prepShutShows[e.key] }); continue; }
        if (e.type !== 'series') { out.push({ key: e.row.id, ids: [e.row.id] }); continue; }
        const open = Boolean(this.prepOpenSeries[e.key]);
        out.push({ key: 's:' + e.key, ids: e.rows.map(r => r.id), open });
        if (open) for (const r of e.rows) out.push({ key: r.id, ids: [r.id] });
      }
      return out;
    },
    prepSelClick(key, ids, on, ev) {
      let todo = ids || [];
      if (ev && ev.shiftKey && this.prepSelLast != null && this.prepSelLast !== key) {
        const units = this.prepSelUnits();
        const a = units.findIndex(u => u.key === this.prepSelLast), b = units.findIndex(u => u.key === key);
        if (a >= 0 && b >= 0) {
          const set = new Set(todo);
          for (const u of units.slice(Math.min(a, b), Math.max(a, b) + 1)) if (!u.open || u.key === key) for (const i of u.ids) set.add(i);
          todo = [...set];
          try { window.getSelection()?.removeAllRanges(); } catch (e) { /* bez výběru textu */ }
        }
      }
      const set = new Set(todo);
      this.prepSel = on ? [...new Set([...this.prepSel, ...todo])] : this.prepSel.filter(i => !set.has(i));
      if (!on) this.prepDropJobsOf(todo);
      this.prepSelLast = key;
    },
    prepRowSelClick(row, ev) {
      this.prepSelClick(row.id, [row.id], ev && ev.target && ev.target.type === 'checkbox' ? ev.target.checked : !this.prepSelSet.has(row.id), ev);
    },
    prepSeriesSelClick(g, ev) {
      this.prepSelClick('s:' + g.key, g.rows.map(r => r.id), ev && ev.target ? ev.target.checked : !this.prepSeriesSel(g), ev);
    },
    // Kliknutí na řádek: se Shiftem výběr úseku, jinak detail zdroje
    prepRowClick(row, ev) {
      if (ev && ev.shiftKey && this.prepSelLast != null) this.prepRowSelClick(row, ev);
      else this.prepOpenDetail(row);
    },
    selDockClearHidden() {
      const hid = new Set(this.prepSelHidden);
      this.prepSel = this.prepSel.filter(i => !hid.has(i));
      this.prepDropJobsOf([...hid]);
    },
    prepNorm(s) {
      return String(s == null ? '' : s).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
    },
    prepHay(r) {
      const f = r.film || {};
      const parts = [f.title, f.year, f.show, f.ep_label, r.name, r.rel, ...(r.jobs || []).map(j => j.out)];
      const raw = parts.filter(x => x != null && x !== '').join(' ');
      // S10 (REV-R2): normalizace (NFD, bez diakritiky) jen jednou pro stejný text – i po obnovení seznamu z Manageru
      let h = PREP_HAY_CACHE.get(raw);
      if (h === undefined) {
        if (PREP_HAY_CACHE.size >= 5000) PREP_HAY_CACHE.clear();
        h = this.prepNorm(raw);
        PREP_HAY_CACHE.set(raw, h);
      }
      return h;
    },
    searchOpenPrep() {
      // z globálního hledání do Přípravy se stejným hledaným textem
      this.prepQ = (this.searchQuery || '').trim();
      this.prepQLive = this.prepQ;                    // přenesené hledání platí hned (bez čekání na psaní)
      this.prepSearchOpen = !!this.prepQ;
      this.switchTab('prep');
    },
    prepResetFilters() {
      this.prepQ = '';
      this.prepSetFilter('all');
    },
    prepOpenDetail(row) {
      if (!row) return;
      this.prepDetailBack = null;
      this.prepDetail.open = true;
      this.prepDetail.id = row.id;
      this.prepDetail.src = null;
      this.prepDetail.error = '';
      this.prepDetail.confirm = '';
      this.prepDetail.showHidden = false;
      this.prepDetail.more = false;      // mobil: další akce v patičce zase sbalené
      this.prepDetail.exp = {};          // náhledy titulů se rozbalují znovu u každého zdroje (2.16.0-dev.7)
      this.prepDetail.thumbs = {};
      this.pushModalHistory();
      this.prepLoadDetail(row.id);
    },
    async prepLoadDetail(id) {
      // jen jeden dotaz na tentýž zdroj; jiný zdroj se načte vždy (2.16.0-dev.15, GUI-2.3.3a – po rychlém přepnutí
      // detailů zůstal druhý natrvalo na „Načítá se…“)
      if (this._prepDetailBusy === id) return;
      this._prepDetailBusy = id;
      try {
        const r = await this.apiFetch('/api/v2/prep/sources/' + encodeURIComponent(id), { cache: 'no-store' });
        const d = await r.json().catch(() => ({}));
        if (this.prepDetail.id !== id) return;
        if (r.ok && d.ok && d.source) {
          this.prepDetail.src = d.source;
          this.prepTlInitVers();
        } else if (!this.prepDetail.src) this.prepDetail.error = this.t('toast_prep_failed');
      } finally {
        if (this._prepDetailBusy === id) this._prepDetailBusy = null;
      }
    },
    prepFmtSize(b) {
      const n = Number(b || 0);
      if (n <= 0) return '';
      if (n < 1024 * 1024 * 1024) return (n / (1024 * 1024)).toFixed(n < 10 * 1024 * 1024 ? 1 : 0) + ' MB';
      return this.formatBytes(n);
    },
    prepCodec(c) {
      const k = String(c || '').toLowerCase();
      return PREP_CODEC_NAMES[k] || String(c || '').toUpperCase();
    },
    prepParentPath(row) {
      const rel = String(row?.rel || '');
      const i = rel.lastIndexOf('/');
      return i > 0 ? rel.slice(0, i) : '/';
    },
    prepKindLabel(row) {
      const info = row?.info || {};
      const k = row?.kind || '';
      const disc = info.disc || (k === 'bd' || k === 'iso_bd' ? 'bd' : (k === 'dvd' || k === 'iso_dvd' ? 'dvd' : (k === 'file' ? 'file' : '')));
      const base = { file: this.t('prep_kind_file'), bd: 'Blu-ray', uhd: 'UHD Blu-ray', dvd: 'DVD' }[disc] || 'ISO';
      if (disc === 'file') {
        const nm = String(row?.name || '');
        const ext = nm.includes('.') ? nm.split('.').pop().toUpperCase() : '';
        const c = ext || String(info.container || '').toUpperCase();
        return c ? `${base} · ${c === 'MATROSKA' ? 'MKV' : c}` : base;
      }
      return k.startsWith('iso') ? `${base} · ISO` : (disc ? `${base} · ${this.t('prep_kind_folder')}` : base);
    },
    prepKindCls(row) {
      const disc = row?.info?.disc || '';
      if (disc === 'uhd') return 'bg-slate-800 border-slate-400 text-slate-100';
      if (disc) return 'bg-slate-900 border-slate-500 text-slate-200';
      return 'bg-slate-900 border-slate-700 text-slate-300';
    },
    prepStatusLabel(row) {
      return this.t('prep_st_' + (row?.status || 'waiting'));
    },
    prepStatusCls(row) {
      const s = row?.status || '';
      if (s === 'ready') return 'bg-emerald-950/60 border-emerald-600/70 text-emerald-300';
      if (s === 'error' || s === 'missing') return 'bg-rose-950/60 border-rose-600/70 text-rose-300';
      if (s === 'cancelled') return 'bg-slate-900 border-slate-700 text-slate-400';
      if (s === 'reading' || s === 'scanning') return 'bg-sky-950/60 border-sky-500/70 text-sky-200 hb-sync-pulse';
      return 'bg-slate-900 border-slate-700 text-slate-300';
    },
    prepLive(row) {
      return (this.prep.live || {})[String(row?.id)] || null;
    },
    prepLivePct(row) {
      const lv = this.prepLive(row);
      const f = Number(lv?.progress?.frac || 0);
      return Math.max(3, Math.min(100, Math.round(f * 100)));
    },
    prepLiveText(row) {
      const lv = this.prepLive(row);
      if (!lv) return '';
      const p = lv.progress || {};
      const el = this.prepFmtSec(lv.elapsed || 0);
      // servisní úlohy (2.16.0-dev.6): sken dělá worker / zdroj čeká na volný worker
      const sv = lv.svc || {};
      if (lv.n > 1) return `${this.t('prep_live_titles', lv.n)} · ${el}`;      // díly a bonusy disku (2.16.0-dev.19)
      if (sv.state === 'wait') return `${this.t('prep_svc_wait')} · ${el}`;
      if (sv.state === 'queue') return `${this.t('prep_svc_queue')} · ${el}`;
      if (sv.state === 'worker') return `${this.t('prep_svc_worker', sv.worker || '?')} · ${el}`;
      if (lv.phase === 'scanning' && p.previews) {
        const step = p.steps > 1 ? `${p.step}/${p.steps} · ` : '';
        return `${step}${this.t('prep_scan_progress', p.title || 1, p.titles || 1, p.preview || 0, p.previews)} · ${el}`;
      }
      return el;
    },
    prepMain(row) {
      return row?.info?.main || null;
    },
    prepIs4k(row) {
      // verze 1080p má smysl jen u 4K zdroje (2.16.0-dev.15, P9 – dřív tlačítko i u 1080p a SD, úloha se pak přeskočila)
      const m = this.prepMain(row) || {};
      return String(m.res || '').toUpperCase() === '4K' || Number(m.height || 0) > 1100 || Number(m.width || 0) > 2600;
    },
    prepSelAny4k() { const sel = this.prepSelSet; return (this.prep.items || []).some(r => sel.has(r.id) && this.prepIs4k(r)); },
    prepMainSub(row) {
      const m = this.prepMain(row);
      if (!m) return '';
      const parts = [];
      if (m.hb && row?.info?.disc !== 'file') parts.push(this.t('prep_title_no', m.hb));
      if (m.mpls) parts.push(m.mpls);
      if (m.codec) parts.push(this.prepCodec(m.codec));
      if (m.source === 'structure') parts.push(this.t('prep_main_from_structure'));
      return parts.join(' · ');
    },
    prepFmtSec(s) {
      const v = Number(s || 0);
      const txt = v < 100 ? v.toFixed(1) + ' s' : Math.round(v) + ' s';
      return this.uiLang === 'cs' ? txt.replace('.', ',') : txt;
    },
    prepFmtDur(sec) {
      const s = Math.max(0, Math.round(Number(sec || 0)));
      const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
      return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}` : `${m}:${String(r).padStart(2, '0')}`;
    },
    prepTitlesText(row) {
      const info = row?.info || {};
      if (!info.titles) return '—';
      return info.titles_long !== undefined && info.titles_long !== info.titles ? `${info.titles_long} / ${info.titles}` : String(info.titles);
    },
    prepTitlesTip(row) {
      const info = row?.info || {};
      if (!info.titles) return '';
      return this.t('prep_titles_tip', info.titles, info.titles_long ?? info.titles, this.prep.limits?.min_duration || 10);
    },
    prepLangName(code) {
      const c = String(code || 'und').toLowerCase();
      return c === 'und' ? this.t('prep_lang_und') : c;
    },
    // Celý název jazyka (důvody stavu a upozornění; neznámý kód zůstane kódem)
    // Jazyky, které v seznamu ještě nejsou, po skupinách pro <select>
    prepLangLeft(have) {
      const h = new Set(have || []);
      const a = this.prepLangAll;
      return { top: a.top.filter(c => !h.has(c)), rest: [...a.rest, 'und'].filter(c => !h.has(c)) };
    },
    // Přidat jazyk na konec, ale před „bez uvedeného jazyka“, když je poslední; první vybraný jazyk si ho přidá s sebou
    prepLangPut(list, code) {
      const l = (list || []).slice();
      if (code !== 'und' && l[l.length - 1] === 'und') l.splice(l.length - 1, 0, code); else l.push(code);
      if (!(list || []).length && code !== 'und') l.push('und');
      return l;
    },
    onbSetLangs(mine, more) {
      const had = this.prepRules.langs || [];
      const l = mine ? [mine, ...(more || []).filter(c => c && c !== mine)] : [];
      if (l.length && (!had.length || had.includes('und'))) l.push('und');
      this.setPrepRule('langs', l, false);
    },
    onbLangAdd(ev) {
      const v = ev && ev.target ? ev.target.value : '';
      if (ev && ev.target) ev.target.value = '';
      if (v && this.onbLangMine) this.onbSetLangs(this.onbLangMine, [...this.onbLangMore, v]);
    },
    prepLangFull(code) {
      const c = String(code || 'und').toLowerCase();
      return (PREP_LANG_NAMES[this.uiLang] || PREP_LANG_NAMES.en)[c] || c;
    },
    prepAudioChips(row) {
      const a = (this.prepMain(row)?.audio || []);
      const out = a.slice(0, 4).map(x => ({ label: `${this.prepLangName(x.lang)} ${x.codec || ''} ${x.ch || ''}`.replace(/\s+/g, ' ').trim(), tip: x.name || '' }));
      if (a.length > 4) out.push({ label: '+' + (a.length - 4), tip: a.slice(4).map(x => `${x.lang} ${x.codec} ${x.ch}`).join(', ') });
      return out;
    },
    prepSubChips(row) {
      // titulky zdroje (převedený film): jazyk + příznak vynucené jako u výsledku úlohy (2.16.0-dev.9; dřív hvězdička)
      const s = (this.prepMain(row)?.subs || []);
      const out = s.slice(0, 6).map(x => ({ label: this.prepLangName(x.lang), flags: x.forced ? this.t('prep_sub_forced') : '', tip: [x.codec, x.name, x.forced ? this.t('prep_forced') : ''].filter(Boolean).join(' · ') }));
      if (s.length > 6) out.push({ label: '+' + (s.length - 6), flags: '', tip: s.slice(6).map(x => x.lang).join(', ') });
      return out;
    },
    prepMarks(row) {
      const m = row?.marks || {};
      const ids = (m.ids || []).map(i => '#' + i).join(', ');
      const out = [];
      if (m.queued) out.push({ k: 'q', label: this.t('prep_mark_queued'), cls: 'bg-sky-950/60 border-sky-600/70 text-sky-200', tip: this.t('prep_mark_tip', ids) });
      if (m.done) out.push({ k: 'd', label: this.t('prep_mark_done'), cls: 'bg-emerald-950/60 border-emerald-600/70 text-emerald-300', tip: this.t('prep_mark_tip', ids) });
      if (m.failed && !m.queued && !m.done) out.push({ k: 'f', label: this.t('prep_mark_failed'), cls: 'bg-slate-900 border-slate-700 text-slate-400', tip: this.t('prep_mark_tip', ids) });
      return out;
    },
    prepWarnings(row) {
      const w = row?.info?.warnings || [];
      const out = [];
      // Do fronty úlohu přeskočilo kvůli varování (výsledek už v Outputs, stejný název ve frontě) – 2.16.0-dev.31
      for (const j of (row?.jobs || [])) {
        for (const code of (this.prepQWarn[j.draft] || [])) {
          const lk = { name_in_outputs: 'prep_qwarn_out', name_in_queue: 'prep_qwarn_queue' }[code] || 'prep_qwarn_other';
          if (!out.some(x => x.k === 'q' + code)) out.push({ k: 'q' + code, label: this.t(lk), tip: this.t('ed_chk_' + code) + ' ' + this.t('prep_qwarn_tip') });
        }
      }
      if (w.includes('numbering_handbrake')) out.push({ k: 'n', label: this.t('prep_warn_numbering'), tip: this.t('prep_warn_numbering_tip') });
      if (w.includes('hb_version_differs')) out.push({ k: 'v', label: this.t('prep_warn_hbver'), tip: this.t('prep_hb_differs', row?.info?.hb_version || '?', this.prep.clusterHbVersion || '?') });
      // ISO, které 7-Zip neotevře (2.16.0-dev.31): HandBrake ho přečetl jako jeden soubor, nebo jako disk
      if (w.includes('iso_own')) out.push({ k: 'io', label: this.t('prep_warn_iso_own'), tip: this.t('prep_warn_iso_own_tip'), info: true });
      if (w.includes('iso_raw')) out.push({ k: 'ir', label: this.t('prep_warn_iso_raw'), tip: this.t('prep_warn_iso_raw_tip') });
      if (w.includes('iso_7z')) out.push({ k: 'i7', label: this.t('prep_warn_iso_7z'), tip: this.t('prep_warn_iso_7z_tip') });
      // Mezera uprostřed zvuku podle údajů v MKV (2.19.0-dev.5) – jen informace, převod si s ní poradí
      if (w.includes('audio_hole')) {
        const holes = row.info.holes || [];
        const list = holes.map(h => this.t('prep_warn_hole_track', this.prepLangFull(h.lang) + ' ' + this.prepCodec(h.codec), this.secTxt(h.ms / 1000))).join(', ');
        out.push({ k: 'ah', label: this.t('prep_warn_hole'), tip: this.t('prep_warn_hole_tip', list), info: true });
      }
      return out;
    },
    prepErrorText(code) {
      // „kód“ nebo „kód + nový řádek + výpis nástroje“ (2.16.0-dev.31) – věta podle kódu, výpis jen v Technických údajích
      const c = String(code || '');
      const m = c.match(/^([a-z][a-z0-9_]{2,40})(?:\n[\s\S]*)?$/);
      const key = 'prep_err_' + (m ? m[1] : c.replace(/[^a-z_]/g, ''));
      const txt = this.t(key);
      return txt !== key ? txt : (c || this.t('toast_prep_failed'));
    },
    prepErrRaw(row) {
      // výpis nástroje k chybě načtení (Technické údaje v detailu zdroje); u chyby bez kódu je výpis už v hlášce
      const c = String(row?.detail || '');
      const m = c.match(/^[a-z][a-z0-9_]{2,40}\n([\s\S]+)$/);
      return m ? m[1] : (row?.info?.iso_7z ? '7-Zip: ' + row.info.iso_7z : '');
    },
    prepErrText(row) {
      if (row?.status === 'missing') return this.t('prep_err_missing');
      if (row?.info?.cut && /^incomplete\b/.test(row.detail || '')) return this.prepCutText(row.info.cut);
      return this.prepErrorText(row?.detail || '');
    },
    prepTimingShort(row) {
      const tm = row?.timings || {};
      if (tm.cache) return this.t('prep_from_cache');
      const tot = (Number(tm.structure || 0) + Number(tm.scan || 0)) / 1000;
      return tot > 0 ? this.prepFmtSec(tot) : '';
    },
    prepTimingTip(row) {
      const tm = row?.timings || {};
      if (!tm || (!tm.structure && !tm.scan && !tm.cache)) return '';
      const base = this.t('prep_timing_tip', this.prepFmtSec((tm.structure || 0) / 1000), this.prepFmtSec((tm.scan || 0) / 1000), tm.scan_titles || 0);
      return tm.cache ? this.t('prep_timing_cache', this.prepFmtSec((tm.cache_ms || 0) / 1000), base) : base;
    },
    prepRunsText(src) {
      return (src?.runs || []).map(r => `${r.list ? this.t('prep_run_list') : this.t('prep_title_no', r.t || 0)}: ${this.prepFmtSec((r.ms || 0) / 1000)}`).join(' · ');
    },
    prepVideoText(m) {
      if (!m) return '—';
      const parts = [];
      if (m.width && m.height) parts.push(`${m.width}×${m.height}`);
      else if (m.res) parts.push(m.res);
      if (m.fps) parts.push(`${Number(m.fps).toFixed(3).replace(/\.?0+$/, '')} fps`);
      if (m.hdr_label || m.hdr) parts.push((m.hdr_label || m.hdr) + (m.hdr_warn === 'dv_no_base' ? ' (' + this.t('prep_hdr_nobase') + ')'
        : (m.hdr_warn === 'dv_meta') ? ' (' + this.t('prep_hdr_nometa') + ')'
        : (this.prepDvPremuxOff(m) ? ' (' + this.t('prep_hdr_premux') + ')' : '')));
      if (m.bit_depth) parts.push(`${m.bit_depth}bit`);
      if (m.par && (m.par[0] !== m.par[1])) parts.push(`PAR ${m.par[0]}:${m.par[1]}`);
      if (m.interlaced) parts.push(this.t('prep_warn_interlaced'));
      return parts.join(' · ') || '—';
    },
    prepCropText(m) {
      return (m && Array.isArray(m.crop)) ? m.crop.join(':') : this.t('prep_crop_after_scan');
    },
    prepTitleVideo(tt) {
      const v = tt?.video || {};
      const res = v.height ? (v.height >= 2000 ? '4K' : `${v.height}${v.format && String(v.format).endsWith('i') ? 'i' : 'p'}`) : '';
      const hdr = v.hdr_label || { hdr10: 'HDR10', hdr10plus: 'HDR10+', dv: v.hdr10plus ? 'DV · HDR10+' : 'DV · HDR10' }[v.hdr] || v.hdr || '';
      return [this.prepCodec(v.codec), res, hdr].filter(Boolean).join(' ');
    },
    // HDR ve sloupci Obraz (2.16.0-dev.10, bod 8.40): Dolby Vision i se základem pro televize bez Dolby Vision („DV · HDR10“),
    // u DV bez základu HDR10 (profil 5 – časté u WEB-DL) upozornění; souhrn z dřívějška bez nových údajů = jen štítek hdr
    prepHdrChips(m) {
      if (!m) return [];
      const out = (m.hdr_label || m.hdr) ? [{ k: 'hdr', label: m.hdr_label || m.hdr, cls: 'hb-chip-strong', tip: this.prepHdrTip(m) }] : [];
      if (m.hdr_warn === 'dv_no_base') out.push({ k: 'warn', label: this.t('prep_hdr_nobase'), cls: 'hb-chip-amber', tip: this.t('prep_hdr_nobase_tip') });
      if (m.hdr_warn === 'dv_meta') out.push({ k: 'warn', label: this.t('prep_hdr_nometa'), cls: 'hb-chip-amber', tip: this.t('prep_hdr_nometa_tip', m.dv_name) });
      if (this.prepDvPremuxOff(m)) out.push({ k: 'warn', label: this.t('prep_hdr_premux'), cls: 'hb-chip-amber', tip: this.t('prep_hdr_premux_tip') });
      // klipy titulu spojit nejdou (2.19.0-dev.1): říct už tady, že film půjde rovnou z disku
      if (m.premux === 'no' && this.state?.settings?.smart_premux) {
        const dv = m.hdr_warn === 'dv_premux';
        out.push({ k: 'pm', label: this.t('prep_premux_no'), cls: dv ? 'hb-chip-amber' : 'hb-chip-slate', tip: this.t('prep_premux_no_tip') + (dv ? ' ' + this.t('prep_premux_no_dv') : '') });
      }
      return out;
    },
    // Dolby Vision z UHD Blu-ray (2.16.0-dev.29): je ve druhé obrazové stopě, zachová ji jen Pre-Mux – bez Smart Pre-Muxu upozornit
    prepDvPremuxOff(m) {
      return !!m && m.hdr_warn === 'dv_premux' && !this.state?.settings?.smart_premux;
    },
    prepHdrTip(m) {
      if (!m) return '';
      if (m.hdr_warn === 'dv_premux') return this.t('prep_hdr_disc_tip', m.hdr_base) + ' ' + this.t(this.prepDvPremuxOff(m) ? 'prep_hdr_premux_tip' : (m.premux === 'no' ? 'prep_premux_no_dv' : 'prep_hdr_premux_on'));
      if (m.dv_name && m.hdr_base) return this.t('prep_hdr_dv_tip', m.dv_name, m.hdr_base);
      if (m.hdr_warn === 'dv_no_base') return this.t('prep_hdr_nobase_tip');
      if ((m.hdr_label || m.hdr) === 'HDR10+') return this.t('prep_hdr_10p_tip');
      return '';
    },
    prepLangList(list) {
      const l = (list || []).map(x => x.lang || 'und');
      return l.length ? (l.slice(0, 8).join(', ') + (l.length > 8 ? ` +${l.length - 8}` : '')) : '—';
    },
    prepFilteredReason(f) {
      if (f.reason === 'duplicate') return this.t('prep_filt_duplicate', f.of || '?');
      if (f.reason === 'repeats') return this.t('prep_filt_repeats');
      return this.t('prep_filt_unreadable');
    },
    // ---------------------------------------------------------------- Nové úlohy: výběr zdrojů (2.16.0-dev.4)
    prepPickRowKind(d) {
      // řádek výběru: film (klik vybere), disk, složka s víc filmy (klik otevře), ukázka; složka vydání s jediným
      // filmem se chová jako film (klik vybere, „Otevřít ›“ ukáže obsah)
      if (d.sample) return 'sample';
      if (d.kind) return 'disc';
      if (this.prepDirSingle(d)) return (Number(d.info.n_discs || 0) + Number(d.info.isos || 0)) ? 'disc' : 'film';
      return 'folder';
    },
    // Zdroj už v Přípravě je (soubor, disk nebo složka s jediným filmem) – podruhé přidat nejde, místo políčka má fajfku
    prepPickListed(r) { return r.kindRow !== 'folder' && Boolean(r.src.in_list || r.src.listed_inside); },
    prepPickIn(r, k) {
      const d = r.src, m = d.marks || {}, els = (d.film_else || {}).code;
      if (k === 'l') return Boolean(d.in_list || d.listed_inside);
      if (k === 'q') return Boolean(m.queued || els === 'film_queued');
      if (k === 'd') return Boolean(m.done || els === 'film_done');
      if (r.kindRow !== 'folder') return !(d.in_list || d.listed_inside || m.queued || m.done);
      // složka s víc filmy: nová je, dokud v ní něco nepřidaného zbývá
      const i = d.info, n = i ? Number(i.videos || 0) + Number(i.isos || 0) + Number(i.n_discs || 0) : 0;
      return !n || Number(d.listed_inside || 0) + Number(m.queued || 0) + Number(m.done || 0) < n;
    },
    prepPickRowClick(r, ev) {
      if (r.kindRow === 'sample' || this.prepPickListed(r)) return;
      if (ev && ev.shiftKey && this.prepPicker.last != null) this.prepPickCheck(r, !this.prepPicker.sel.includes(r.src.rel), ev);
      else if (r.kindRow === 'folder') this.prepBrowse(r.src.rel);
      else this.prepPickCheck(r, !this.prepPicker.sel.includes(r.src.rel), ev);
    },
    // Zaškrtávátko a kliknutí na řádek ve výběru zdrojů: Shift dá celému úseku od posledního kliknutí stav kliknutého
    // řádku (jako ve Frontě); úsek bere jen to, co okno ukazuje (po hledání jen nalezené), vzorky nikdy
    prepPickCheck(r, on, ev) {
      if (!r || r.kindRow === 'sample' || this.prepPickListed(r)) return;
      const p = this.prepPicker;
      p.sel = this.rangeSelect(this.prepPickFound.map(x => ({ id: x })),
        on ? p.sel.filter(x => x !== r.src.rel) : [...new Set([...p.sel, r.src.rel])], p.last, r.src.rel, ev);
      p.last = r.src.rel;
    },
    prepFilmsText(n, eps) {
      const k = n === 1 ? '1' : (n >= 2 && n <= 4 ? '2' : '5');
      return this.t((eps ? 'prep_eps_' : 'prep_films_') + k, n);
    },
    prepPickContentKey(r) {
      // pořadí ve sloupci Obsah: disky, filmy, díly a seriály, složky podle počtu filmů; null = neví se nebo nic uvnitř
      const i = r.isDir ? r.src.info : null;
      if (r.isDir && !r.src.kind && !i) return null;
      const n = r.isDir && !r.src.kind ? Number(i.videos || 0) + Number(i.isos || 0) + Number(i.n_discs || 0) : 1;
      if (!n) return null;
      const tags = this.prepPickContent(r).tags;
      const serial = tags.some(g => g.k === 'series' || g.k === 'ep');
      return [serial ? 2 : (r.kindRow === 'disc' ? 0 : (r.kindRow === 'film' ? 1 : 3)), n, tags.length ? tags[0].text : ''];
    },
    prepPickStateKey(r) {
      // pořadí ve sloupci Stav: nic, neúspěšné, v seznamu, ve frontě, převedeno
      return Math.max(0, ...this.prepPickState(r).map(s => ({ f: 1, l: 2, q: 3, d: 4 }[s.k] || 0)));
    },
    prepPickContent(r) {
      // sloupec Obsah: počet filmů u složky + štítky
      const d = r.src;
      const tags = [];
      if (r.isDir) {
        for (const g of this.prepDirTags(d)) tags.push(g);
      } else if (d.kind === 'iso') {
        tags.push({ k: 'iso', text: 'ISO', cls: 'bg-slate-800 border-slate-500 text-slate-100', tip: '' });
      } else if (!d.sample) {
        const ext = d.name.includes('.') ? d.name.split('.').pop().toUpperCase() : '';
        if (ext) tags.push({ k: 'ext', text: ext, cls: 'bg-sky-950/60 border-sky-700/70 text-sky-200', tip: '' });
        if (d.ep) tags.push({ k: 'ep', text: d.ep, cls: 'bg-slate-800 border-slate-500 text-slate-100', tip: '' });
        if (d.remux) tags.push({ k: 'remux', text: 'REMUX', cls: 'bg-amber-950/60 border-amber-600/70 text-amber-200', tip: this.t('prep_tag_remux_tip') });
      }
      let lead = '';
      if (r.kindRow === 'folder' && d.info) {
        const discs = Number(d.info.isos || 0) + Number(d.info.n_discs || 0), n = Number(d.info.videos || 0) + discs;
        // seriál: díly; seriál na discích počet dílů nezná – počet disků je ve štítku
        if (d.info.series && n) lead = discs ? '' : this.prepFilmsText(n, true);
        else lead = n ? this.prepFilmsText(n) : this.t('prep_no_films');
      }
      return { lead, tags };
    },
    prepPickState(r) {
      // sloupec Stav ve výběru: v seznamu / ve frontě / převedeno (u složky počty uvnitř)
      const d = r.src, m = d.marks || {}, out = [];
      const film = r.kindRow !== 'folder';
      if (m.queued) out.push({ k: 'q', text: film ? this.t('prep_mark_queued') : this.t('prep_mark_queued_n', m.queued), cls: 'bg-sky-950/60 border-sky-600/70 text-sky-200' });
      if (m.done) out.push({ k: 'd', text: film ? this.t('prep_mark_done') : this.t('prep_mark_done_n', m.done), cls: 'bg-emerald-900/60 border-emerald-500/70 text-emerald-200' });
      if (m.failed && !m.queued && !m.done) out.push({ k: 'f', text: this.t('prep_mark_failed'), cls: 'bg-slate-900 border-slate-700 text-slate-400' });
      const e = d.film_else || {};
      if (e.code && film) out.push({ k: 'e', text: this.t((e.ep ? 'prep_mark_ep_' : 'prep_mark_film_') + (e.code === 'film_done' ? 'done' : 'queued')), tip: this.prepReasonText(e) + (e.name ? '\n' + e.name : ''), cls: e.code === 'film_done' ? 'border-emerald-600/70 text-emerald-300' : 'border-sky-600/70 text-sky-300' });
      if (d.in_list) out.push({ k: 'l', text: this.t('prep_picker_in_list'), cls: 'border-emerald-700/70 text-emerald-300' });
      else if (d.listed_inside) out.push({ k: 'l', text: film ? this.t('prep_picker_in_list') : this.t('prep_listed_n', d.listed_inside), cls: 'border-emerald-700/70 text-emerald-300' });
      return out;
    },
    prepFmtDate(ts) {
      const n = typeof ts === 'number' ? ts * 1000 : Date.parse(ts || '');
      if (!n) return '';
      const d = new Date(n);
      return `${d.getDate()}. ${d.getMonth() + 1}. ${d.getFullYear()}`;
    },
    prepSelName(rel) {
      const s = String(rel || '');
      return s.includes('/') ? s.slice(s.lastIndexOf('/') + 1) : (s || 'Inputs');
    },
    prepPickSetSort(k) { if (this.prepPicker.sort !== k) this.prepPickSortBy(k); },
    prepPickSortBy(k) {
      const p = this.prepPicker;
      if (p.sort === k) p.dir = p.dir === 'asc' ? 'desc' : 'asc';
      else { p.sort = k; p.dir = k === 'size' || k === 'changed' ? 'desc' : 'asc'; }
      try { localStorage.setItem('hb_prep_picker_sort', p.sort + ':' + p.dir); } catch (e) { /* jen pohodlí */ }
    },
    prepPickToggleAll(on) {
      // zaškrtávátko v záhlaví: všechny zobrazené řádky (po hledání jen nalezené), výběr z jiných složek zůstane
      const found = new Set(this.prepPickFound);
      const rest = this.prepPicker.sel.filter(x => !found.has(x));
      this.prepPicker.sel = on ? rest.concat(this.prepPickFound) : rest;
    },
    // ---------------------------------------------------------------- Nové úlohy: seznam (2.16.0-dev.4)
    prepSetFilter(k) {
      this.prepFilter = k;
      try { localStorage.setItem('hb_prep_filter', k); } catch (e) { /* jen pohodlí */ }
    },
    // Řazení kliknutím na záhlaví (2.16.0-dev.8): stejný sloupec = obrátit směr, jiný = jeho výchozí směr
    prepSortBy(k, fromSelect) {
      const defDir = { added: 'desc', name: 'asc', year: 'desc', size: 'desc', res: 'desc', preset: 'asc', out: 'asc', state: 'asc' };
      if (!fromSelect && this.prepSortKey === k) this.prepSortDir = this.prepSortDir === 'asc' ? 'desc' : 'asc';
      else { this.prepSortKey = k; this.prepSortDir = defDir[k] || 'asc'; }
      try { localStorage.setItem('hb_prep_sort', this.prepSortKey + ':' + this.prepSortDir); } catch (e) { /* jen pohodlí */ }
    },
    prepAriaSort(k) { return this.prepSortKey === k ? (this.prepSortDir === 'asc' ? 'ascending' : 'descending') : 'none'; },
    prepBreakName(s) { return String(s || '').replace(/([._\-])/g, '$1\u200b'); },
    prepLoadPrefs() {
      try {
        const f = localStorage.getItem('hb_prep_filter');
        if (f) this.prepFilter = f;
        const s = localStorage.getItem('hb_prep_sort');
        // starší uložené hodnoty (new / old / name / year / size / state) → klíč a směr
        const old = { new: ['added', 'desc'], old: ['added', 'asc'], name: ['name', 'asc'], year: ['year', 'desc'], size: ['size', 'desc'], state: ['state', 'asc'] };
        const kd = s ? (s.includes(':') ? s.split(':') : old[s]) : null;
        if (kd) { this.prepSortKey = kd[0]; this.prepSortDir = kd[1] === 'asc' ? 'asc' : 'desc'; }
      } catch (e) { /* jen pohodlí */ }
    },
    prepState(row) {
      // štítek stavu práce: Načítá se, Zkontrolovat, Připraveno, Ve frontě, Převedeno, Nenalezeno, Chyba načtení
      const k = (row && row.state && row.state.k) || 'loading';
      const cls0 = {
        loading: 'bg-sky-950/60 border-sky-500/70 text-sky-200 hb-sync-pulse',
        review: 'bg-amber-950/60 border-amber-500/80 text-amber-200',
        measure: 'bg-sky-950/60 border-sky-500/70 text-sky-200',
        ready: 'bg-slate-900 border-slate-400 text-slate-100',
        queued: 'bg-sky-950/60 border-sky-600/70 text-sky-200',
        done: 'bg-emerald-900/50 border-emerald-500/70 text-emerald-200',
        missing: 'bg-slate-800 border-slate-600 text-slate-300',
        error: 'bg-rose-950/60 border-rose-600/70 text-rose-300'
      }, cls = cls0[k] || 'bg-slate-900 border-slate-600 text-slate-300';
      const busy = k === 'loading' && PREP_ACTIVE.includes(row.status) ? this.prepBusy.get(row.id) : null;
      if (busy && !busy.run) return { k, label: this.t('prep_state_wait_read'), cls: cls0.measure, job: 0 };
      const label = (k === 'error' && row.status === 'cancelled') ? this.t('prep_st_cancelled') : this.t('prep_state_' + k);
      // 2.16.0-dev.28: „Převádí se“ místo „Ve frontě“ a číslo úlohy, na kterou štítek vede (job)
      if (k === 'queued') {
        const ids = row.state.queued_ids || [], run = ids.find(i => this.prepQueueRun.get(Number(i)));
        return run ? { k, run: true, job: run, ...this.prepRunLook(), label: this.t('prep_state_running') } : { k, label, cls, job: ids[0] || 0 };
      }
      if (k === 'ready' && row.state.send) return { k, label: this.t('prep_state_send'), cls: 'bg-sky-950/60 border-sky-600/70 text-sky-200', job: 0 };
      if (k === 'ready') {                                             // preset teprve vybere měření zrna: ještě není Připraveno (2.20.0-dev.17)
        const d = this.prepAllJobs(row).filter(j => j.kind === 'draft');
        if (d.length && d.every(j => this.prepJobK(j) === 'measure')) return d.length === 1 ? this.prepJobState(d[0], row) : { k: 'measure', label: this.t('prep_state_measure'), cls: cls0.measure, job: 0 };
      }
      return { k, label, cls, job: (k === 'done' && row.state.done_job) || 0 };
    },
    prepRunLook() { return { cls: 'hb-chip-run' }; },
    // Odeslaná úloha: queued / running / done / failed – Fronta ví o začátku převodu dřív než seznam Přípravy
    prepSentKind(j) {
      if (!['queued', 'running'].includes(j.k)) return j.k;
      const r = this.prepQueueRun.get(Number(j.job));
      return (r === undefined ? j.k === 'running' : r) ? 'running' : 'queued';
    },
    prepQueuedKinds(row) {
      const ids = (row.state || {}).queued_ids || [];
      const sent = new Map(this.prepAllJobs(row).filter(j => j.kind === 'sent').map(j => [Number(j.job), j]));
      const ks = ids.map(i => this.prepSentKind(sent.get(Number(i)) || { k: 'queued', job: i }));
      return ks.length ? [...new Set(ks)] : ['queued'];
    },
    // Preset úlohy teprve vybere měření zrna (2.20.0-dev.17): do té doby to není „Připraveno“ a preset podle roku se neukazuje jako hotová věc
    prepBusyCls(b) { return b ? (b.run ? 'hb-row-run' : b.what === 'size' ? '' : 'hb-row-wait') : ''; },
    prepGroupBusy(g) {
      // série: zrno se měří jen na několika dílech, ostatní úkony se počítají přes všechny díly
      const bs = g.rows.map(r => this.prepBusy.get(r.id)).filter(Boolean);
      if (!bs.length) return null;
      const b = bs.find(x => x.run) || bs[0], part = bs.filter(x => x.what === b.what).reduce((a, x) => a + (x.f || 0), 0), n = g.rows.length;
      if (b.what === 'size') return { what: b.what, run: bs.some(x => x.run), f: part / bs.length || null, w: '' };
      const need = b.what === 'grain' ? Math.min(this.prep.grainEps || 4, n) : n;
      const done = b.what === 'grain' ? g.rows.filter(r => (r.jobs || []).some(j => j.grain && j.grain.s != null)).length : n - bs.length;
      return { what: b.what, run: bs.some(x => x.run), f: Math.min(1, (Math.min(done, need) + part) / need) || null, w: '' };
    },
    prepNowText(x) { return [this.t('prep_now_' + x.what), x.name, x.f > 0 ? Math.round(x.f * 100) + ' %' : '', x.w].filter(Boolean).join(' · '); },
    prepMeasuring(j) { return Boolean(j) && j.kind !== 'sent' && j.hold === true; },
    prepJobK(j) { return this.prepMeasuring(j) && j.k === 'ready' && !j.send ? 'measure' : j.k; },
    prepPresetVal(j) { return this.prepMeasuring(j) ? '__hold' : j.preset_key || ''; },
    prepEstOf(j) { return this.prepMeasuring(j) ? null : j.est; },
    prepJobState(j, row) {
      if (this.prepJobK(j) === 'measure') {
        const x = row ? (this.prep.grain || {})[row.id + ':' + (j.title || 1)] : null, run = Boolean(x) && x.st !== 'wait';
        return { k: 'measure', job: 0, label: !run ? this.t('prep_state_measure_wait') : this.t('prep_state_measure') + (x.f > 0 ? ' ' + Math.round(x.f * 100) + ' %' : ''), cls: 'bg-sky-950/60 border-sky-500/70 text-sky-200' + (run ? ' hb-sync-pulse' : '') };
      }
      if (j.send && j.k === 'ready') return { label: this.t('prep_state_send'), cls: 'bg-sky-950/60 border-sky-600/70 text-sky-200' };
      return j.k === 'review'
        ? { label: this.t('prep_state_review'), cls: 'bg-amber-950/60 border-amber-500/80 text-amber-200' }
        : { label: this.t('prep_state_ready'), cls: 'bg-slate-900 border-slate-400 text-slate-100' };
    },
    prepCutText(c) { return this.cutText(c) + this.t(c.grow ? 'prep_cut_grow' : 'prep_cut_miss'); },
    prepReasonText(r) {
      const c = (r && r.code) || '';
      if (c === 'no_lang') return this.t(r.others ? 'prep_why_no_lang_others' : 'prep_why_no_lang', this.prepLangFull(r.lang || 'ces'));
      if (c === 'verify_preset') return this.t('prep_why_verify_preset', r.year || '');
      if (c === 'failed') return this.t('prep_why_failed', r.job || '?');
      if (c === 'film_done') return this.t(r.ep ? 'prep_why_ep_done' : 'prep_why_film_done', [r.res, this.prepFmtDate(r.at)].filter(Boolean).join(', '));
      if (c === 'film_queued') return this.t(r.ep ? 'prep_why_ep_queued' : 'prep_why_film_queued', r.job || '?');
      if (c === 'prefill_failed') return this.t('prep_why_prefill_failed');
      if (c === 'cuts') return this.t('prep_why_cuts', r.n || 2);
      if (c === 'incomplete') return this.prepCutText(r).replace(/^./, x => x.toLowerCase());
      if (c === 'crop_diff') return this.t('prep_why_crop_' + (r.side || 'tb'), r.a || 0, r.b || 0);
      if (c === 'bonus_disc') return this.t('prep_why_bonus_disc', this.prepFilmNameById(r.film));
      return this.t('prep_why_' + c);
    },
    // Řádek s důvodem; film převedený nebo čekající z jiného zdroje vede kliknutím na tu úlohu (2.19.0-dev.4)
    prepReasonLine(r, cls = 'text-amber-300') {
      const film = r.code === 'film_done' || r.code === 'film_queued';
      return { k: 'r' + r.code, text: this.prepReasonText(r), cls, go: film ? { job: r.job, k: r.code === 'film_done' ? 'done' : 'queued' } : null, tip: film && r.name ? this.t('prep_why_film_tip', r.name) : '' };
    },
    prepStateLines(row) {
      // řádky pod stavem: důvody ke kontrole, chyba načtení, poznámky (upraveno ručně, převedeno dříve, úlohy)
      const st = row.state || {};
      const out = [];
      if (st.k === 'review' && !(this.prepAllJobs(row).length > 1)) for (const r of st.reasons || []) out.push(this.prepReasonLine(r));
      if (st.k === 'review' && this.prepAllJobs(row).length > 1) {
        // u zdroje s víc úlohami jen důvody celého zdroje (víc verzí filmu, díly…); důvody úloh jsou u úloh ve stromu
        for (const r of st.reasons || []) if (['cuts', 'episodes', 'bonus_disc', 'no_titles', 'prefill_failed'].includes(r.code)) out.push({ k: 'r' + r.code, text: this.prepReasonText(r), cls: 'text-amber-300' });
      }
      if (st.k === 'error') out.push({ k: 'err', text: this.prepErrText(row), cls: 'text-rose-300' });
      if (st.k === 'missing') out.push({ k: 'miss', text: this.t('prep_state_missing_sub') + (row.missing_since ? ' (' + this.prepFmtDate(row.missing_since) + ')' : ''), cls: 'text-slate-400' });
      const multi = this.prepAllJobs(row).length > 1;
      if (st.k === 'queued' && (st.queued_ids || []).length && !multi) out.push({ k: 'q', text: this.t('prep_state_jobs', (st.queued_ids || []).map(i => '#' + i).join(', ')), cls: 'text-slate-400' });
      if (st.k === 'done') out.push({ k: 'd', text: this.t('prep_state_done_sub', this.prepFmtDate(st.done_at), st.done_job || '?'), cls: 'text-slate-400' });
      if (st.elsewhere && !out.some(x => x.k === 'r' + st.elsewhere.code)) out.push(this.prepReasonLine(st.elsewhere, 'text-slate-400'));
      if (st.done_before && st.k !== 'done') out.push({ k: 'db', text: this.t('prep_state_done_before', this.prepFmtDate(st.done_at)), cls: 'text-emerald-300/80' });
      if (st.manual && ['ready', 'review'].includes(st.k)) out.push({ k: 'man', text: this.t('prep_state_manual'), cls: 'text-sky-300/80' });
      if (st.prefill) out.push({ k: 'pf', text: this.t('prep_state_prefill'), cls: 'text-slate-400' });
      // tituly disku (2.16.0-dev.5): sken zaškrtnutého titulu, rozpracované úlohy navíc u zdroje ve frontě, bonusy
      if (st.titles) out.push({ k: 'tl', text: this.t('prep_state_titles'), cls: 'text-slate-400' });
      if (st.k === 'queued' && st.drafts_left && !multi) out.push({ k: 'dl', text: this.t('prep_state_drafts_left', st.drafts_left), cls: 'text-amber-300/90' });
      const ts = row.tsum || {};
      if (ts.bonus_of) out.push({ k: 'bo', text: this.t('prep_state_bonus_of', this.prepFilmNameById(ts.bonus_of)), cls: 'text-slate-300' });
      else if (ts.extras_on) out.push({ k: 'bx', text: this.t('prep_state_extras', ts.extras_on), cls: 'text-slate-300' });
      return out;
    },
    prepFilmNameById(id) {
      const r = (this.prep.items || []).find(x => Number(x.id) === Number(id));
      return r ? this.prepFilmTitle(r) : ('#' + id);
    },
    prepFilmTitle(row) {
      const ser = row.tsum && row.tsum.series;
      if (ser) return ser.year ? `${ser.show} (${ser.year})` : ser.show;
      const f = row.film || {};
      const t = f.title || row.name || '';
      if (f.ep_label) return t + ' ' + f.ep_label + (f.ep_title ? ' · ' + f.ep_title : '');     // díl se jménem (P15)
      return (f.year ? `${t} (${f.year})` : t) + (f.extra ? ' · ' + this.t('prep_bonus') : '');
    },
    prepFilmSub(row) {
      // druh a velikost; datový tok má v řádku vlastní prvek (data-prep-bitrate, tip s podrobnostmi)
      const parts = [this.prepKindLabel(row)];
      const ser = row.tsum && row.tsum.series;
      if (ser) parts.unshift(this.t('prep_ser_row', ser.season, ser.n || 0));
      if (row.size) parts.push(this.prepFmtSize(row.size));
      return parts.join(' · ');
    },
    prepMainJob(row) { return ((row && row.jobs) || [])[0] || null; },
    prepJobLabel(row, j) {
      if (j.variant === '1080p') return this.t('prep_job_1080p');
      if (j.variant === 'episode') { const ep = j.episode || {}; return this.t('prep_job_episode', this.prepEpCode(ep.s, ep.e), j.title || '?'); }
      if (j.variant === 'extra') {
        const x = j.extra || {};
        return this.t('prep_job_extra', x.name || String(j.out || '').replace(/\.[^.]+$/, ''), this.t('prep_tl_kind_' + (x.kind || 'other')));
      }
      if (j.variant === 'cut') return j.edition ? this.t('prep_job_cut_ed', j.edition) : this.t('prep_job_cut', j.title || '?');
      const m = this.prepMain(row) || {};
      const res = j.res || m.res || '';
      return (res ? res + ' ' : '') + (row.info && row.info.disc && row.info.disc !== 'file' && j.title ? this.t('prep_job_title_n', j.title) : '');
    },
    // Změřené zrno (2.20.0-dev.1): číslo s čárkou nebo tečkou podle jazyka, změna RF se znaménkem
    fmtN1(x) { return Number(x || 0).toLocaleString(this.uiLang === 'cs' ? 'cs-CZ' : 'en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 }); },
    prepRfDelta(x) { const n = Number(x) || 0; return (n > 0 ? '+' : (n < 0 ? '−' : '')) + Math.abs(n).toLocaleString(this.uiLang === 'cs' ? 'cs-CZ' : 'en-US'); },
    prepGrainLvl(s) { const i = this.prepGrain.max.findIndex(m => Number(s) < m); return i < 0 ? this.prepGrain.max.length : i; },
    prepGrainKind(s, year) {                                         // druh obrazu pro sílu zrna; „podle roku“ = do hranice Analog, jinak Digital (2.20.0-dev.19)
      const k = this.prepGrain.kind[this.prepGrainLvl(s)];
      return k !== 'year' ? k : Number(year) > 0 && Number(year) <= this.prepYears.analog_until ? 'analog' : 'digital';
    },
    prepGrainText(w) {
      const lvl = this.t('prep_grain_lvl_' + (w.lvl === undefined ? this.prepGrainLvl(w.s) : w.lvl));
      return w.rf ? this.t('prep_preset_why_grain_rf', this.fmtN1(w.s), lvl, this.prepRfDelta(w.rf)) : this.t('prep_preset_why_grain', this.fmtN1(w.s), lvl);
    },
    prepGrainTip(j, chosen = false) {
      // údaje navíc k presetu: jak se zrno měřilo a co by vyšlo jinak
      const g = j.grain || {}, w = j.preset_why || {}, out = [];
      if (g.s === undefined && w.sn === undefined) return '';
      const s = g.d !== undefined ? g.d : g.s;
      if (chosen && s !== undefined) {
        const y = (w.rec || w).year, k = this.t('set_ptab_kind_' + this.prepGrainKind(s, y));
        out.push(y && this.prepGrain.kind[this.prepGrainLvl(s)] === 'year' ? this.t('prep_grain_tip_pick_fy', this.fmtN1(s), y, k) : this.t('prep_grain_tip_pick', this.fmtN1(s), k));
      }
      if (!chosen && w.sn) out.push(this.t('prep_grain_tip_season', w.sn));
      if (g.n) out.push(this.t('prep_grain_tip', g.n, this.fmtN1(g.lo), this.fmtN1(g.hi)));
      if (!chosen && w.fy) out.push(this.t('prep_grain_tip_fy', w.year));
      else if (!chosen && w.ykind && w.ykind !== w.kind) out.push(this.t('prep_grain_tip_year', w.year, this.t('set_ptab_kind_' + w.ykind)));
      return out.join('\n');
    },
    // Odhad velikosti výsledku (2.20.0-dev.1); warn = nejspíš nebude o moc menší než zdroj
    estGb(b) {                                                       // odhad na dvě platná místa
      const n = Math.max(0, b) / 1024 ** 3;
      return n >= 10 ? Math.round(n) + ' GB' : n >= 1 ? this.fmtN1(n) + ' GB' : Math.max(1, Math.round(n * 102.4) * 10) + ' MB';
    },
    estGb2(lo, hi) {                                                 // rozmezí [od, do], jednotka jen jednou
      const a = this.estGb(lo), b = this.estGb(hi), u = b.slice(-3);
      return [a.endsWith(u) ? a.slice(0, -3) : a, b];
    },
    prepEst(e) {
      if (!e || !e.b) return null;
      const gb = this.estGb;                                         // změřeno na ukázkách (2.20.0-dev.16), nebo odhad z historie
      const tip = [e.m ? this.t(e.nr ? 'prep_est_tip_near' : 'prep_est_tip_test', e.m, gb(e.lo), gb(e.hi)) : this.t(e.un ? 'prep_est_tip_new' : e.src ? 'prep_est_tip_src' : 'prep_est_tip', gb(e.lo), gb(e.hi), this.formatBytes(e.src))];
      if (e.rf2) tip.push(this.t('prep_est_tip_rf', Number(e.rf2).toLocaleString(this.uiLang === 'cs' ? 'cs-CZ' : 'en-US'), gb(e.b2)));
      return { text: '≈ ' + gb(e.b) + (e.un ? ' ?' : ''), tip: tip.join('\n'), warn: Boolean(e.warn) };          // „?“ = s takovým nastavením kodéru se tu ještě nepřevádělo (2.20.0-dev.17)
    },
    // Změřené zrno u úlohy ve Frontě, v Dokončených a v detailu (2.20.0-dev.17); starší úlohy znají jen sílu
    jobGrainNote(job) {
      const g = job && job.grain, tip = [];
      if (!g) return null;
      if (g.sn) tip.push(this.t('prep_grain_tip_season', g.sn));
      if (g.n) tip.push(this.t('prep_grain_tip', g.n, this.fmtN1(g.lo), this.fmtN1(g.hi)));
      if (g.fy) tip.push(this.t('prep_grain_tip_fy', g.fy));
      else if (g.yk) tip.push(this.t('prep_grain_tip_year', g.yr, this.t('set_ptab_kind_' + g.yk)));
      if (g.rf) tip.push(this.t('ed_grain_rf', this.prepRfDelta(g.rf)) + '.');
      return { t: this.t('prep_preset_why_grain', this.fmtN1(g.s), this.t('prep_grain_lvl_' + (g.l === undefined ? this.prepGrainLvl(g.s) : g.l))), tone: 'slate', tip: tip.join('\n') };
    },
    prepRolesNote(row, j) {
      // porovnává se zvuk stop: komentář a zvukový popis se teprve poznají (2.20.0-dev.3)
      const x = j && j.kind !== 'sent' ? (this.prep.roles || {})[row.id + ':' + (j.title || 1)] : null;
      return !x ? '' : (x.st === 'wait' || !(x.f > 0) ? this.t('prep_roles_wait') : this.t('prep_roles_run', Math.round(x.f * 100)));
    },
    prepGrainNote(row, j) {
      // preset je zatím podle roku: zrno se měří, teprve se změří, nebo se to nepovedlo
      if (j.kind === 'sent' || j.hold === 'roles' || this.prepJobK(j) === 'measure' || !(j.hold || (j.grain && j.grain.err && this.setS.prep_grain !== false))) return '';
      const x = (this.prep.grain || {})[row.id + ':' + (j.title || 1)];
      if (!x || x.st === 'wait') return this.t(j.hold ? 'prep_grain_wait' : 'prep_grain_err');
      return x.f > 0 ? this.t('prep_grain_run', Math.round(x.f * 100)) : this.t('prep_grain_run0');
    },
    edGrain() {
      // editor: síla zrna a o kolik se podle ní posunulo RF presetu
      const g = ((((this.ed || {}).m || {}).item || {}).HBCluster || {}).grain;
      if (!g || g.s === undefined) return '';
      const txt = this.t('ed_grain', this.fmtN1(g.s), this.t('prep_grain_lvl_' + this.prepGrainLvl(g.s)));
      return g.rf ? txt + ' · ' + this.t('ed_grain_rf', this.prepRfDelta(g.rf)) : txt;
    },
    prepPresetWhy(j) {
      // proč tento preset (sloupec Preset): podle roku, pro sérii, zvoleno, výchozí z Nastavení …
      const w = j.preset_why || {}, s = j.grain ? (j.grain.d !== undefined ? j.grain.d : j.grain.s) : undefined;
      if (j.kind === 'sent') {                                       // odeslaná úloha: jen zrno, ať jde dohledat i později (2.20.0-dev.17)
        if (w.reason === 'grain' && w.key === j.preset_key) return { text: this.prepGrainText(w), tip: this.prepGrainTip(j) };
        return s === undefined ? { text: '' } : { text: this.t('prep_preset_why_grain', this.fmtN1(s), this.t('prep_grain_lvl_' + this.prepGrainLvl(s))), tip: this.prepGrainTip(j, true) };
      }
      if (!j.preset_key) return { text: this.t('prep_preset_pick'), warn: true };
      if (this.prepMeasuring(j)) return { text: '', warn: false };
      if (w.key && w.key !== j.preset_key) {
        return { text: j.variant === '1080p' ? this.t('prep_preset_why_1080p') : this.t('prep_preset_why_chosen'), warn: false, tip: this.prepGrainTip(j, true) };
      }
      const r = w.reason || '';
      if (r === 'grain') return { text: this.prepGrainText(w), warn: false, tip: this.prepGrainTip(j) };
      const ver = Boolean(w.verify) && j.k === 'review';                                  // po potvrzení už neupozorňovat (dev.26)
      if (r === 'year') return { text: this.t(ver ? 'prep_preset_why_year_verify' : 'prep_preset_why_year', w.year || ''), warn: ver };
      if (r === 'table') return { text: this.t('prep_preset_why_table'), warn: false };     // bez roku – preset z tabulky (2.16.0-dev.9)
      if (r === 'series') return { text: this.t('prep_preset_why_series'), warn: false };
      if (r === 'setting') return { text: this.t('prep_preset_why_setting'), warn: false };
      if (r === 'chosen') return { text: this.t('prep_preset_why_chosen'), warn: false, tip: this.prepGrainTip(j, true) };
      if (r === 'bonus' || r === 'bonus_film' || r === 'bonus_setting') return { text: this.t('prep_preset_why_' + r), warn: false };
      return { text: '', warn: false };
    },
    // Zvuk a titulky ve výsledku úlohy jako štítky (2.16.0-dev.9): štítek na stopu, výsledek („→ passthru“ – výraz HandBrake,
    // od 2.16.0-dev.10; „→ AC3 448 5.1“) slabší barvou; upozornění „chybí zvuk“ zvlášť nad štítky – jen dokud úloha čeká na
    // kontrolu, po potvrzení nebo odeslání do fronty zmizí (2.16.0-dev.26)
    prepAudioWarn(j) {
      return (j && j.k === 'review' && j.no_audio_first && j.lang) ? this.t('prep_audio_no_lang', this.prepLangFull(j.lang)) : '';
    },
    // Kanály stopy výsledku jako u štítků zdroje a ve výsledku („2.0“, „5.1“): HandBrake hlásí rozložení slovy (stereo,
    // mono, quad …) – kratší popis se do štítku vejde i s „→ passthru“ (2.16.0-dev.10)
    prepChLabel(ch) {
      const s = String(ch || '').replace(/\(.*\)$/, '').trim().toLowerCase();
      return { mono: '1.0', stereo: '2.0', downmix: '2.0', quad: '4.0', hexagonal: '6.0', octagonal: '8.0' }[s] || s;
    },
    // Jádro DTS, které sloučení DTS-HD MA s jádrem vynechá (2.16.0-dev.17): „drop“ = vynechá se (úloha / preset),
    // „auto“ = podle dnešního Nastavení – seznam ho neukáže jako další stopu výsledku (dřív „zdvojené“ jazyky)
    prepDtsMerged(flag) { return flag === 'drop' || (flag === 'auto' && (this.state.settings || {}).dts_hd_mode === 'merge'); },
    prepAudioOutChips(j) {
      return (((j || {}).tracks || {}).audio || []).map((a, i) => ({ a, i })).filter(x => !this.prepDtsMerged(x.a.core)).map(({ a, i }) => {
        const src = [a.lang, a.src, this.prepChLabel(a.ch)].filter(Boolean).join(' ');
        // 2.16.0-dev.14: LPCM 1:1 (doplněk HB Clusteru) a záložní AC3 z pravidel stop poznat i v seznamu
        let res = a.copy ? this.t('prep_audio_copy') : [a.enc, a.br ? a.br : '', a.mix === 'stereo' ? '2.0' : (a.mix === '5point1' ? '5.1' : (a.mix === 'mono' ? '1.0' : ''))].filter(Boolean).join(' ');
        // LPCM s Auto Passthru podle Nastavení: rozhodne dnešní Nastavení (LPCM 1:1), jinak záložní AC3 / záložní kodér
        let lp = a.lpcm || '';
        if (lp === 'auto') lp = (this.state.settings || {}).lpcm_passthru !== false ? 'keep' : (a.sib ? 'drop' : 'conv');
        if (lp === 'keep') res = this.t('prep_audio_lpcm_keep');
        else if (lp === 'drop') res = this.t('prep_audio_lpcm_drop');
        else if (lp === 'conv') res = this.t('prep_audio_lpcm_conv');
        if (a.role === 'ac3') res += ' · ' + this.t('prep_audio_fb');
        const rl = a.rl ? this.t(a.rl === 'ad' ? 'prep_rl_ad' : 'prep_commentary') : '';      // komentář, zvukový popis (2.20.0-dev.3)
        if (rl) res += ' · ' + rl;
        const core = this.prepDtsMerged(a.merged) ? ' ' + this.t('prep_audio_core_merged') : '';
        return { k: 'a' + i, lc: rl ? '' : a.lang || 'und', src, res, tip: `${src}${core} → ${res}` + (rl && a.rl !== 'name' ? '\n' + this.t('prep_rl_tip_' + a.rl) : ''), fb: a.role === 'ac3', lpcm: lp };
      });
    },
    prepSubsOutChips(j) {
      // titulky: štítek jazyka s příznaky (vynucené, SDH, vypálené); hledání cizí řeči jako vlastní štítek
      return (((j || {}).tracks || {}).subs || []).map((x, i) => {
        if (x.lang === 'fas') return { k: 's' + i, lc: '', lang: this.t('prep_sub_fas'), flags: '', tip: this.t('prep_sub_fas') };
        const flags = [x.forced ? this.t('prep_sub_forced') : '', x.sdh ? 'SDH' : '', x.burn ? this.t('prep_sub_burn') : ''].filter(Boolean).join(' · ');
        return { k: 's' + i, lc: x.lang || 'und', lang: x.lang || 'und', flags, tip: [x.lang || 'und', flags].filter(Boolean).join(' · ') };
      });
    },
    // Souhrn stop dílů jedné série (2.20.0-dev.15): eps = [{ n: 'S01E02', j: úloha }]. Zvlášť zvuk a titulky: štítky v pořadí,
    // které má většina dílů, počet jen u stopy, která není všude, a díly, které se od většiny liší (i čím). Oranžově jen jazyk, který většina dílů má a některým
    // chybí – jiný formát téhož jazyka je v pořádku. Díly, které se ještě načítají, se nepočítají.
    prepTracksOf(eps) {
      const list = eps.filter(x => x.j && x.j.tracks), total = list.length;
      if (total < 2) return null;
      const side = (chips, main, sub) => {
        const all = new Map(), langs = new Map(), sets = new Map();
        for (const x of list) {
          const seen = {}, keys = [];
          for (const c of chips(x.j)) {
            const txt = (main(c) + ' ' + sub(c)).trim();
            const k = txt + '#' + (seen[txt] = (seen[txt] || 0) + 1);      // dvě stejné stopy v jednom díle jsou dvě položky
            keys.push(k);
            if (!all.has(k)) all.set(k, { k, txt, main: main(c), sub: sub(c), lc: c.lc, at: all.size, n: 0 });
            all.get(k).n++;
            if (c.lc) langs.set(c.lc, (langs.get(c.lc) || new Set()).add(x));
          }
          const s = keys.join('|');
          if (!sets.has(s)) sets.set(s, { keys, eps: [] });
          sets.get(s).eps.push(x);
        }
        if (!all.size) return null;
        const base = [...sets.values()].reduce((a, b) => (b.eps.length > a.eps.length ? b : a));
        const miss = l => { const n = l ? (langs.get(l) || new Set()).size : total; return n < total && n * 2 > total; };
        const pos = c => { const i = base.keys.indexOf(c.k); return i < 0 ? 1000 - c.n : i; };      // stopy většiny ve svém pořadí, pak to, co je navíc
        const v = [...all.values()].sort((a, b) => pos(a) - pos(b) || a.at - b.at).map(c => ({ ...c, cnt: c.n < total ? c.n + '/' + total : '', warn: pos(c) < 900 && c.n < total && miss(c.lc),
          tip: c.txt + '\n' + (c.n < total ? this.t('prep_trk_some', c.n, total) : this.t('prep_trk_all', total)) }));
        const nm = ks => ks.map(k => all.get(k).txt).join(', ');
        const diff = [...sets.values()].filter(x => x !== base).flatMap(x => x.eps.map(ep => {
          const less = base.keys.filter(k => !x.keys.includes(k)), more = x.keys.filter(k => !base.keys.includes(k));
          const how = [less.length ? this.t('prep_trk_less', nm(less)) : '', more.length ? this.t('prep_trk_more', nm(more)) : ''].filter(Boolean).join('; ');
          return { n: ep.n, how: how || this.t('prep_trk_order'), i: list.indexOf(ep) };
        })).sort((a, b) => a.i - b.i);
        return { chips: v.slice(0, 7), rest: Math.max(0, v.length - 7), restTip: v.slice(7).map(c => c.txt + (c.cnt ? ' ' + c.cnt : '')).join('\n'), diff, warn: v.some(c => c.warn), total };
      };
      return { audio: side(j => this.prepAudioOutChips(j), c => c.src, c => '→ ' + c.res), subs: side(j => this.prepSubsOutChips(j), c => c.lang, c => c.flags) };
    },
    prepTrkDiffText(s) { return this.t('prep_trk_diff', s.diff.slice(0, 3).map(x => x.n).join(', ')) + (s.diff.length > 3 ? ' +' + (s.diff.length - 3) : ''); },
    prepTrkDiffTip(s) {
      const v = s.diff.slice(0, 14);
      return { head: this.t('prep_trk_diff_head'), rows: [], items: v.map(x => [x.n, x.how]), note: s.diff.length > v.length ? '+ ' + (s.diff.length - v.length) : '' };
    },
    prepRowDim(row) { return ['done', 'missing'].includes((row.state || {}).k); },
    // Strom Nových úloh (2.16.0-dev.13, bod 8.45): třídy buňky Film – díl seriálu jako větev pod hlavičkou série
    // (poslední díl └), rozbalený zdroj s víc úlohami vede čáru dolů k úlohám
    // Pod řádkem celého seriálu (2.19.0-dev.4) je vše o úroveň hlouběji: série, díly, úlohy dílu.
    prepTreeCls(e, ri, row) {
      const open = this.prepAllJobs(row).length > 1 && this.prepJobsOpen(row);
      if (e.type !== 'series') return open ? 'hb-tree-open' : '';
      const last = ri === e.rows.length - 1 ? 'is-last' : '';
      if (e.sub) return ['hb-tree-cell', 'hb-tree-l2', last, e.last ? '' : 'hb-tree-through', open ? 'hb-tree-open3' : ''];
      return ['hb-tree-cell', last, open ? 'hb-tree-open2' : ''];
    },
    prepTreeJobCls(e, ri, ji, row) {
      const last = ji === this.prepAllJobs(row).length - 1;
      if (e.type !== 'series') return ['hb-tree-cell', last ? 'is-last' : ''];
      if (e.sub) return ['hb-tree-cell', 'hb-tree-l3', last ? 'is-last' : '', e.last ? '' : 'hb-tree-through', ri < e.rows.length - 1 ? 'hb-tree-through2' : ''];
      // úlohy dílu seriálu: druhá úroveň; čára série vede dál, pokud pod dílem jsou další díly
      return ['hb-tree-cell', 'hb-tree-l2', last ? 'is-last' : '', ri < e.rows.length - 1 ? 'hb-tree-through' : ''];
    },
    // Prokládání v seznamu (2.16.0-dev.13): úloha prokládání odstraní (filtr), nebo ho nechává; u úlohy z doby před dev.13
    // a u zdroje s víc úlohami jen „Prokládaný“ jako dřív
    prepDeintChip(row, j) {
      const m = this.prepMain(row) || {};
      // úloha zná svůj titul (2.16.0-dev.15, Gemini R10): progresivní bonus nebo díl nezdědí prokládání hlavního titulu
      const inter = j && j.interlaced != null ? Boolean(j.interlaced) : Boolean(m.interlaced || (j && j.interlaced));
      if (j && j.deint) {
        const f = { decomb: 'Decomb', yadif: 'Yadif', bwdif: 'Bwdif' }[j.deint] || j.deint;
        return { label: this.t('prep_deint_on'), cls: 'hb-chip-sky', tip: this.t('prep_deint_on_tip', f) };
      }
      if (j && j.deint === '' && inter) return { label: this.t('prep_deint_off'), cls: 'hb-chip-amber', tip: this.t('prep_deint_off_tip') };
      if (inter) return { label: this.t('prep_warn_interlaced'), cls: 'hb-chip-amber', tip: this.t('prep_warn_interlaced_tip') };
      return null;
    },
    // Do fronty rovnou z řádku (2.16.0-dev.26): i úloha Zkontrolovat s mírným důvodem (chybí čeština, ověřit preset) – kliknutí
    // je souhlas. Bez presetu a u disku, který čeká na rozhodnutí o titulech, ne (Manager by ji přeskočil)
    prepJobCanQueue(j) {
      return Boolean(j) && !j.send && (j.k === 'ready' || (j.k === 'review' && !(j.reasons || []).some(r => PREP_HARD_REVIEW.includes(r.code))));
    },
    prepRowQueue(row) {
      if (!row || !['ready', 'review'].includes((row.state || {}).k) || this.prepSrcBlocked(row)) return [];
      return (row.jobs || []).filter(j => this.prepJobCanQueue(j));
    },
    // Do fronty po varování čeká na druhé kliknutí (2.16.0-dev.31): týká se úloh, které první kliknutí přeskočilo
    prepQueueArmed(jobs) {
      if (!String(this.prepConfirm || '').startsWith('qw:')) return false;
      const ids = this._prepQwIds || [];
      return (jobs || []).some(j => ids.includes(j.draft));
    },
    prepQueueRowLabel(row) {
      const q = (row.jobs || []).filter(j => this.prepJobCanQueue(j)), force = q.some(j => j.k === 'review');
      if (this.prepQueueArmed(q)) return this.t('ed_queue_anyway');
      if (!force && q.length && q.every(j => this.prepMeasuring(j))) return this.t('prep_act_queue_hold');
      if ((row.jobs || []).length > 1) return this.t(force ? 'prep_queue_force' : 'prep_act_queue_n', q.length);
      return this.t(force ? 'prep_act_queue_force' : 'prep_act_queue');
    },
    prepTableMissing(key) {
      // preset v buňce tabulky, který už v seznamu presetů není (smazaný, nebo vestavěný z jiné verze HandBrake)
      const k = String(key || '');
      if (!k || k === 'manual' || !this.presets.loaded) return false;
      return !(this.presets.items || []).some(p => p.key === k);
    },
    setPrepTableCell(r, k, v) {
      if (!PREP_TABLE_RES.includes(r) || !PREP_TABLE_KINDS.includes(k)) return;
      const t = JSON.parse(JSON.stringify(this.prepTable));
      t[r][k] = String(v || 'manual');
      this.setPrepSetting('prep_preset_table', t);
    },
    setPrepTableCodec(codec, grain) {
      const t = JSON.parse(JSON.stringify(this.prepTable));
      for (const r of PREP_TABLE_RES) for (const k of PREP_TABLE_KINDS) t[r][k] = prepCodecPreset(t[r][k], codec, grain);
      this.setPrepSetting('prep_preset_table', t);
    },
    // Pole s okamžitým uložením při opuštění (:value + @change – Nastavení → Nové úlohy, tituly disku, sloty grafiky):
    // rozepsaná hodnota se drží tady, dokud pole neopustíte. Bez toho ji vrátilo každé obnovení stránky
    // (dotaz na stav po 2 s, první znak v Nastavení) – Vue u :value při překreslení vždy vrací uloženou hodnotu.
    setDraftVal(key, cur) { return Object.prototype.hasOwnProperty.call(this.setDraft, key) ? this.setDraft[key] : cur; },
    setDraftInput(key, ev) { this.setDraft = { ...this.setDraft, [key]: ev.target.value }; },
    setDraftDone(key) {
      if (!Object.prototype.hasOwnProperty.call(this.setDraft, key)) return;
      const d = { ...this.setDraft };
      delete d[key];
      this.setDraft = d;
    },
    setPrepYears(key, v) {
      const n = Math.min(2100, Math.max(1900, Math.round(Number(v)) || PREP_YEARS_DEFAULT[key] || 2001));
      const y = { ...this.prepYears, [key]: n };
      if (key === 'analog_until' && y.verify_until < n) y.verify_until = n;    // přechodné období nikdy záporné
      if (key === 'verify_until' && n < y.analog_until) y.verify_until = y.analog_until;
      this.setPrepSetting('prep_year_rules', y);
    },
    setPrepGrain(key, i, v) {
      const g = JSON.parse(JSON.stringify(this.prepGrain));
      if (key === 'max') {
        // hranice jdou vzestupně: vyšší hranice se posune, když ji nižší předběhne
        g.max[i] = Math.min(20, Math.max(i ? g.max[i - 1] : 0.1, Math.round((Number(String(v).replace(',', '.')) || PREP_GRAIN_DEFAULT.max[i]) * 100) / 100));
        for (let k = i + 1; k < g.max.length; k++) g.max[k] = Math.max(g.max[k], g.max[k - 1]);
      } else g[key][i] = key === 'rf' ? Number(v) || 0 : String(v);
      this.setPrepSetting('prep_grain_rules', g);
    },
    prepGrainReset() {
      if (!this.prepGrainResetArmed) {
        this.prepGrainResetArmed = true;
        clearTimeout(this._prepGrainResetTimer);
        this._prepGrainResetTimer = setTimeout(() => { this.prepGrainResetArmed = false; }, 4000);
        return;
      }
      this.prepGrainResetArmed = false;
      this.setPrepSetting('prep_grain_rules', JSON.parse(JSON.stringify(PREP_GRAIN_DEFAULT)));
    },
    prepTableReset() {
      // Obnovit výchozí tabulku i hranice roků – dvojí potvrzení (přepíše vlastní nastavení)
      if (!this.prepTableResetArmed) {
        this.prepTableResetArmed = true;
        clearTimeout(this._prepTableResetTimer);
        this._prepTableResetTimer = setTimeout(() => { this.prepTableResetArmed = false; }, 4000);
        return;
      }
      this.prepTableResetArmed = false;
      if (!this.state.settings) return;
      this.state.settings.prep_preset_table = JSON.parse(JSON.stringify(PREP_TABLE_DEFAULT));
      this.state.settings.prep_year_rules = { ...PREP_YEARS_DEFAULT };
      this.saveGlobalSettings();
    },
    prepCleanBtn() {
      if (this.prepCleanOne) { this.prepCleanPick(this.prepCleanOne); return; }
      if (this.prepCleanOpen) { this.prepCleanClose(); return; }
      this.prepConfirmClean = '';
      this.prepCleanOpen = true;
    },
    prepCleanClose() {
      clearTimeout(this._prepCleanTimer);
      this.prepConfirmClean = '';
      this.prepCleanOpen = false;
    },
    prepCleanPick(kind) {
      // Uklidit převedené, nenalezené, nebo obojí: dvojí potvrzení, maže jen řádky seznamu (soubory v Inputs se nemění)
      if (this.prepConfirmClean !== kind) {
        this.prepConfirmClean = kind;
        clearTimeout(this._prepCleanTimer);
        this._prepCleanTimer = setTimeout(() => { this.prepConfirmClean = ''; }, 4000);
        return;
      }
      this.prepCleanClose();
      const ks = kind === 'both' ? ['done', 'missing'] : [kind];
      this.prepRemoveIds((this.prep.items || []).filter(r => ks.includes((r.state || {}).k)).map(r => r.id));
    },
    async prepRemoveIds(ids) {
      if (!ids.length) return;
      const d = await this.prepPost('/api/v2/prep/remove', { ids });
      if (d) this.toast(this.t('toast_prep_removed', d.count || 0), 'success');
      this.prepSel = this.prepSel.filter(i => !ids.includes(i));
      this.prepFetch(true);
    },
    prepRemoveOne(row) {
      // Odebrat jeden řádek (Nenalezeno): dvojí potvrzení
      if (this.prepConfirmRow !== row.id) {
        this.prepConfirmRow = row.id;
        clearTimeout(this._prepRowTimer);
        this._prepRowTimer = setTimeout(() => { this.prepConfirmRow = 0; }, 4000);
        return;
      }
      this.prepConfirmRow = 0;
      this.prepRemoveIds([row.id]);
    },
    // Štítek stavu v Přípravě (2.16.0-dev.28): Ve frontě / Převádí se / Chyba → Fronta, Převedeno → Dokončené; úloha tam
    // několikrát zapulzuje. Mezitím doběhlou úlohu najde v Dokončených.
    prepGo(st) { if (st && st.job) { this.prepDetail.open = false; this.jobReveal(st.job, ['done', 'trial'].includes(st.k)); } },
    prepGoTip(st) { return st && st.job ? this.t(['done', 'trial'].includes(st.k) ? 'prep_act_open_done' : 'prep_act_open_job') + ' (#' + st.job + ')' : ''; },
    async jobReveal(id, done) {
      id = Number(id || 0);
      if (!id) { this.switchTab('queue'); return; }
      if (!done && (this.state.queue || []).some(j => Number(j.id) === id)) { this.switchTab('queue'); this.queueReveal(id); return; }
      const has = () => (this.historyList || []).some(h => Number(h.id) === id);
      this.switchTab('history');
      if (!has()) await this.fetchHistory();
      if (!has()) { this.toast(this.t('toast_prep_job_gone', id), 'info'); return; }
      this.historyReveal(id);
    },
    jobFiltersOff() {
      // filtr by úlohu schoval – zrušit ho (jinak není kam posunout)
      this.searchQuery = '';
      this.filterStatus = 'ALL';
      ['filterPreset', 'filterWorker', 'filterVersion', 'filterRes', 'filterPremux', 'filterEncDev'].forEach(k => { this[k] = ''; });
      this.filterNetFallback = false;
      this.filterIneffective = false;
    },
    // Posun stránky: dokreslit karty fronty nebo řádky Přípravy na dvě obrazovky dopředu; nahoře zase jen první
    listGrow() {
      const q = this.activeTab !== 'prep', shown = q ? 'queueShown' : 'prepShown', h = q ? 'queueCardH' : 'prepRowH';
      if (window.scrollY < 200) {
        if (this[shown] > LIST_FIRST && !this.isDragging && !this.flashJob) this[shown] = LIST_FIRST;
        return;
      }
      const el = document.querySelector(q ? '[data-queue-rest]' : '[data-prep-rest]');
      const box = q ? this.$refs.sortableContainer : document.querySelector('[data-prep-body], [data-prep-cards]');
      const n = !box ? 0 : (q ? box.children.length : box.querySelectorAll('[data-prep-row], [data-prep-card], [data-prep-grp]').length);
      if (!el || !n) return;
      this[h] = Math.max(50, Math.round(box.offsetHeight / n) + (q ? 10 : 0));
      const need = window.innerHeight * 3 - el.getBoundingClientRect().top;
      if (need > 0) this[shown] += Math.max(20, Math.ceil(need / this[h]));
    },
    queueReveal(id) {
      this.queueView = 'list';
      if (!this.filteredQueue.some(j => Number(j.id) === id)) this.jobFiltersOff();
      const i = this.otherJobs.findIndex(j => Number(j.id) === id);
      if (i >= 0 && this.enablePagination && this.perPage < 10000) this.queuePage = Math.floor(i / this.perPage) + 1;
      this.queueShown = Math.max(this.queueShown, (this.enablePagination ? i % this.perPage : i) + 10);
      this.jobFlash(`[data-id="${id}"], [data-act-job="${id}"]`, id);
    },
    historyReveal(id) {
      if (!this.filteredHistory.some(h => Number(h.id) === id)) this.jobFiltersOff();
      const i = this.sortedHistory.findIndex(h => Number(h.id) === id);
      if (i >= 0) this.historyPage = Math.floor(i / this.historyPerPage) + 1;
      this.jobFlash(`[data-hist-row="${id}"]`, id);
    },
    jobFlash(sel, id, n = 12) {
      this.flashJob = 0;
      this.$nextTick(() => {
        const el = document.querySelector(sel);
        if (!el) { if (n > 0) setTimeout(() => this.jobFlash(sel, id, n - 1), 150); return; }
        el.scrollIntoView({ block: 'center', behavior: 'smooth' });
        this.flashJob = id;
        clearTimeout(this._flashJobTimer);
        this._flashJobTimer = setTimeout(() => { this.flashJob = 0; }, 4200);
      });
    },
    // 2.16.0-dev.17 (N1): disk se seriálem nabídne všechny díly (againOpen), jinak nová úloha v editoru jako dřív
    prepAgain(row) { if (row && row.tsum && row.tsum.series) this.againOpen(row); else this.edOpenDraft(row, { isNew: true }); },
    // Detail zdroje → editor / hromadné úpravy / Převést znovu (2.16.0-dev.17): po zavření okna zpět do detailu zdroje
    prepDetailLeave(src) {
      this.prepDetailBack = src ? src.id : null;
      this.prepDetail.open = false;
    },
    prepDetailReturn() {
      const id = this.prepDetailBack;
      if (id == null) return;
      setTimeout(() => {
        if (this.prepDetailBack !== id) return;
        // mezitím otevřené další okno (Do fronty a další, Upravit vybrané) – vrátí se až po jeho zavření
        if (this.ed?.open || this.me?.open || this.again?.open || this.prepDetail.open) return;
        this.prepDetailBack = null;
        this.prepOpenDetail({ id });
      }, 0);
    },
    prepDetailEditable(src) { return ((src && src.jobs) || []).filter(j => ['ready', 'review'].includes(j.k)); },
    prepDetailEdit(src) {
      // víc rozpracovaných úloh (díly seriálu, film s bonusy) = Upravit vybrané nad všemi; jedna = editor úlohy
      const ed = this.prepDetailEditable(src);
      this.prepDetailLeave(src);
      if (ed.length > 1) { this.meOpen({ drafts: ed.map(j => j.draft) }); return; }
      const j = ed[0] || (src.jobs || [])[0];
      this.edOpenDraft(src, j ? { draft: j.draft } : {});
    },
    prepDetailAgain(src) { this.prepDetailLeave(src); this.prepAgain(src); },
    // mobilní karta zdroje (2.16.0-dev.18, N10): u víc rozpracovaných úloh „Upravit všechny (N)“ jako v detailu, dřív jen první
    prepEditLabel(src) { const n = this.prepDetailEditable(src).length; return n > 1 ? this.t('prep_act_edit_all', n) : this.t('prep_act_edit'); },
    prepCardEdit(row) {
      const ed = this.prepDetailEditable(row);
      if (ed.length > 1) this.meOpen({ drafts: ed.map(x => x.draft) });
      else this.edOpenDraft(row, { draft: (ed[0] || (row.jobs || [])[0] || {}).draft });
    },
    prepToggleJobs(row) { this.prepOpenJobs = { ...this.prepOpenJobs, [row.id]: !this.prepJobsOpen(row) }; },
    prepJobsOpen(row) {
      // víc úloh pod filmem: rozbalené, u filmu s mnoha bonusy (víc než 4 úlohy) sbalené – jde rozbalit ▸
      const v = this.prepOpenJobs[row.id];
      return v === undefined ? this.prepAllJobs(row).length <= 4 : v !== false;
    },
    prepAllJobs(row) { return (row && this.prepJobsMap[row.id]) || []; },
    prepOne(row) { const a = this.prepAllJobs(row); return a.length === 1 ? a[0] : null; },
    prepSentState(j) {
      // stav odeslané úlohy ve stromu: Ve frontě #12, Převádí se #12, Převedeno 14. 12., Chyba #12
      const k = this.prepSentKind(j);
      if (k === 'running') return { k, job: j.job, label: this.t('prep_job_st_running', j.job), ...this.prepRunLook() };
      if (k === 'done') return { k, job: j.job, label: j.done_at ? this.t('prep_job_st_done_at', this.prepFmtDate(j.done_at)) : this.t('prep_state_done'), cls: 'bg-emerald-900/50 border-emerald-500/70 text-emerald-200' };
      if (k === 'trial') return { k, job: j.job, label: j.done_at ? this.t('prep_job_st_trial_at', this.prepFmtDate(j.done_at)) : this.t('prep_job_st_trial'), cls: 'bg-slate-900 border-slate-600 text-slate-300' };
      if (k === 'failed') return { k, job: j.job, label: this.t('prep_job_st_failed', j.job), cls: 'bg-rose-950/60 border-rose-600/70 text-rose-300' };
      return { k, job: j.job, label: this.t('prep_job_st_queued', j.job), cls: 'bg-sky-950/60 border-sky-600/70 text-sky-200' };
    },
    prepAnyJobState(j, row) { return j.kind === 'sent' ? this.prepSentState(j) : this.prepJobState(j, row); },
    prepRowSummary(row) {
      // souhrn zdroje s víc úlohami (N8): „Ve frontě 3 · Zkontrolovat 1 · Připraveno 1 · Převedeno 1“
      const all = this.prepAllJobs(row);
      if (all.length < 2) return [];
      const c = {}, job = {};
      for (const j of all) {
        const k = j.kind === 'sent' ? this.prepSentKind(j) : this.prepJobK(j);
        c[k] = (c[k] || 0) + 1;
        if (j.kind === 'sent' && !job[k]) job[k] = j.job;                 // štítek vede na první úlohu v tom stavu
      }
      const cls = { running: this.prepRunLook().cls, queued: 'bg-sky-950/60 border-sky-600/70 text-sky-200', review: 'bg-amber-950/60 border-amber-500/80 text-amber-200',
        measure: 'bg-sky-950/60 border-sky-500/70 text-sky-200', ready: 'bg-slate-900 border-slate-400 text-slate-100', done: 'bg-emerald-900/50 border-emerald-500/70 text-emerald-200',
        trial: 'bg-slate-900 border-slate-600 text-slate-300', failed: 'bg-rose-950/60 border-rose-600/70 text-rose-300' };
      return ['running', 'queued', 'review', 'measure', 'ready', 'done', 'trial', 'failed'].filter(k => c[k]).map(k => ({ k, n: c[k], job: job[k] || 0, label: this.t('prep_sum_' + k, c[k]), cls: cls[k] }));
    },
    prepToggleSeries(g) { this.prepOpenSeries = { ...this.prepOpenSeries, [g.key]: !this.prepOpenSeries[g.key] }; },
    prepToggleShow(g) { this.prepShutShows = { ...this.prepShutShows, [g.key]: !this.prepShutShows[g.key] }; },
    prepGroupOpen(g) { return g.type === 'show' ? !this.prepShutShows[g.key] : Boolean(this.prepOpenSeries[g.key]); },
    prepGroupRows(e) { return e.type === 'film' ? [e.row] : (e.type === 'series' && this.prepOpenSeries[e.key] ? e.rows : []); },
    prepGroupShown(e) { const v = this.prepGroupRows(e), m = this.prepWin.max[e.key]; return m ? v.slice(0, m) : v; },
    prepGroupTree(g) {
      const open = this.prepGroupOpen(g);
      return g.sub ? ['hb-tree-cell', g.last ? 'is-last' : '', open ? 'hb-tree-open2' : ''] : [open ? 'hb-tree-open' : ''];
    },
    prepGroupTitle(g) { return g.show + (g.type === 'series' && g.season != null ? ' · ' + this.t('prep_series_season', g.season) : ''); },
    prepGroupSub(g) { return g.type === 'show' ? this.t('prep_show_sub', g.seasons, g.rows.length) : this.t('prep_series_eps', g.rows.length); },
    prepGroupMeasuring(g) { return g.rows.length > 0 && g.rows.every(r => this.prepMeasuring(this.prepMainJob(r))); },
    prepGroupMixed(g) { return new Set(g.rows.map(r => (this.prepMainJob(r) || this.prepAllJobs(r)[0] || {}).preset_key || '')).size > 1; },
    // Do fronty pro celou sérii i seriál (2.19.0-dev.4): připravené díly v pořadí tabulky. Na díly ke kontrole se zeptá pod
    // řádkem stejně jako lišta výběru.
    prepGroupJobs(g) { return g.rows.flatMap(r => this.prepRowQueue(r)); },
    prepGroupReady(g) { const q = this.prepGroupJobs(g), n = q.filter(j => j.k === 'ready').length; return { n: n || q.length, force: !n && q.length > 0, hold: q.length > 0 && q.every(j => this.prepMeasuring(j)), armed: this.prepQueueArmed(q) }; },
    prepJobQueueLabel(j) { return this.t(j.k === 'review' ? 'prep_act_queue_force' : this.prepMeasuring(j) ? 'prep_act_queue_hold' : 'prep_act_queue'); },
    prepGroupQueueLabel(g) {
      const x = this.prepGroupReady(g);
      if (!x.armed && !x.force && x.hold) return this.t('prep_act_queue_hold');
      return x.armed ? this.t('ed_queue_anyway') : this.t(x.force ? 'prep_queue_force' : 'prep_act_queue_n', x.n);
    },
    prepQueueGroup(g) {
      const q = this.prepGroupJobs(g);
      if (this.prepQueueArmed(q)) this.prepQueueJobs(q);
      else this.prepQueueAskFor(q, g.key);
    },
    prepSeriesSel(g) { const sel = this.prepSelSet; return g.rows.length > 0 && g.rows.every(r => sel.has(r.id)); },
    prepSeriesSummary(g) {
      const c = {};
      const job = {};
      for (const r of g.rows) {
        const st = this.prepState(r), k = st.run ? 'running' : st.k;
        c[k] = (c[k] || 0) + 1;
        if (!job[k]) job[k] = st.job;
      }
      const order = ['review', 'loading', 'error', 'measure', 'ready', 'running', 'queued', 'done', 'missing'];
      const k = order.find(x => c[x]) || 'loading';
      return { k, job: job[k] || 0, label: this.t('prep_state_' + k) + ' ' + c[k] + '/' + g.rows.length,
        cls: k === 'running' ? this.prepRunLook().cls : this.prepState({ state: { k } }).cls };
    },
    prepSeriesPresetKey(g) {
      // společný preset dílů ve skupině (nebo '' – různé / bez presetu)
      // i z odeslaných úloh (2.16.0-dev.28 – po Do fronty zůstalo jen „Preset pro sérii…“)
      if (this.prepGroupMeasuring(g)) return '__hold';
      const keys = new Set(g.rows.map(r => (this.prepMainJob(r) || this.prepAllJobs(r)[0] || {}).preset_key || ''));
      return keys.size === 1 ? [...keys][0] : '';
    },
    async prepSeriesSetPreset(g, key, whole) {
      // prázdná volba (2.16.0-dev.15, R11) = zrušit preset série: zapamatovaný preset pryč, díly s výchozím presetem
      if (this.prepBulkBusy) return;
      this.prepBulkBusy = 'series';
      let d = null;
      try {
        d = await this.prepTaskRun('/api/v2/prep/series', { show: g.show, season: whole ? null : g.season, preset_key: key || '' }, { action: 'series', value: key || '' });
      } finally {
        this.prepBulkBusy = '';
      }
      if (d) this.toast(this.t(key === 'auto' ? 'toast_prep_rec' : key ? (whole ? 'toast_prep_series_show' : 'toast_prep_series_season') : 'toast_prep_series_cleared', d.applied || 0), key === 'auto' && !d.applied ? 'warn' : 'success');
      this.prepFetch(true);
    },
    // Potvrdit sérii (2.16.0-dev.15, R4): chybějící jazyk je u celé série v pořádku – jedno potvrzení, platí i pro díly
    // načtené později. Díl, kterému chybí jazyk, který ostatní díly mají, zůstane Zkontrolovat.
    prepSeriesMissLang(rows) {
      for (const r of rows || []) {
        for (const j of r.jobs || []) {
          if (j.k !== 'review') continue;
          const x = (j.reasons || []).find(z => z.code === 'no_lang' && !z.others);
          if (x) return x.lang || 'ces';
        }
      }
      return '';
    },
    prepSeriesOfRow(row) {
      // seriál na disku: řádek zdroje je celá série (údaje z výběru titulů)
      const ser = row && row.tsum && row.tsum.series;
      return ser ? { show: ser.show, season: ser.season, rows: [row] } : null;
    },
    async prepSeriesConfirm(g, lang) {
      if (!g || !lang) return;
      const key = 'sc:' + g.show + '|' + g.season;
      if (this.prepConfirm !== key) {
        this.prepConfirm = key;
        clearTimeout(this._prepConfirmTimer);
        this._prepConfirmTimer = setTimeout(() => { if (this.prepConfirm === key) this.prepConfirm = ''; }, 4000);
        return;
      }
      this.prepConfirm = '';
      const d = await this.prepPost('/api/v2/prep/series/confirm', { show: g.show, season: g.season == null ? null : g.season, lang });
      if (d) this.toast(this.t('toast_prep_series_confirmed', this.prepLangFull(lang)), 'success');
      this.prepFetch(true);
    },
    async prepBulk(action, value, scope) {
      // hromadné úpravy vybraných řádků (preset, RF, pravidla stop znovu, verze 1080p, název podle šablony); preset, RF
      // a pravidla stop jdou na vybrané úlohy (zaškrtnutý zdroj = všechny jeho úlohy, 2.16.0-dev.11).
      // scope (2.16.0-dev.13): { ids, drafts } – stejné akce z detailu jednoho zdroje bez výběru v tabulce
      const onJobs = ['preset', 'rf', 'rules', 'reviewed'].includes(action);
      const ids = scope ? scope.ids : this.prepSel;
      const drafts = scope ? scope.drafts : this.prepSelJobIds;
      if ((onJobs ? !drafts.length : !ids.length) || this.prepBulkBusy) return;
      // Preset a RF u vybraného zdroje (2.16.0-dev.15, P11): film a jeho verze – bonusy jen když jsou vybrané samy
      // (Manager to u zdrojů hlídá; dřív web rozbalil zdroj do všech úloh včetně bonusů)
      const filmsOnly = ['preset', 'rf'].includes(action);
      const kept = filmsOnly ? this.prepBonusesKept(ids, scope ? [] : this.prepSelJobs) : 0;
      this.prepBulkBusy = action;
      try {
        let body;
        if (filmsOnly) body = { action, ids: ids.slice(), draft_ids: (scope ? [] : this.prepSelJobs).slice(), value: value == null ? null : value };
        else if (onJobs) body = { action, draft_ids: drafts.slice(), value: value == null ? null : value };
        else body = { action, ids: ids.slice(), value: value == null ? null : value };
        const d = await this.prepTaskRun('/api/v2/prep/bulk', body, { action, value: value == null ? null : value });
        if (d) {
          const sk = (d.skipped || []).length;
          this.toast(this.t(action === 'preset' && value === '' ? 'toast_prep_rec' : 'toast_prep_bulk_' + action, d.done || 0) + (sk ? ' ' + this.t('toast_prep_bulk_skipped', sk) : '')
            + (kept ? ' ' + this.t('toast_prep_bulk_extras_kept', kept) : ''), sk && !d.done ? 'warn' : 'success');
        }
      } finally {
        this.prepBulkBusy = '';
        this.prepFetch(true);
      }
    },
    async prepQueueDrafts(ids, force = false) {
      // Do fronty v pořadí tabulky: úlohy Připraveno, s force i Zkontrolovat s mírným důvodem (uživatel je tím potvrdil);
      // úlohy s varováním (stejný název…) se přeskočí, řeší je editor
      if (!ids.length || this.prepBulkBusy) return;
      this.prepBulkBusy = 'queue';
      try {
        const val = force === 'warn' ? 'warn' : (force ? 'force' : '');
        const d = await this.prepTaskRun('/api/v2/prep/bulk', { action: 'queue', draft_ids: ids, ...(val ? { value: val } : {}) }, { action: 'queue' });
        if (d) {
          // 2.16.0-dev.31: úlohu jen s varováním (výsledek už v Outputs, stejný název ve frontě) pošle druhé kliknutí do 8 s –
          // dřív se tiše přeskočila, i když řádek ukazoval Připraveno
          const warn = (d.skipped || []).filter(x => x.warn && x.draft);
          const sk = (d.skipped || []).length - warn.length;
          const qw = { ...this.prepQWarn };
          for (const id of ids) delete qw[id];
          for (const x of warn) qw[x.draft] = x.checks || [];
          this.prepQWarn = qw;
          const later = d.waiting ? this.t('toast_prep_queue_later', d.waiting) : '';
          let msg = (d.done || !later ? this.t('toast_prep_queued_n', d.done || 0) + (later ? ' ' : '') : '') + later + (sk ? ' ' + this.t('toast_prep_queue_skipped', sk) : '');
          if (warn.length && val !== 'warn') {
            const why = [...new Set(warn.flatMap(x => x.checks || []))].map(c => this.t({ name_in_outputs: 'prep_qwarn_out', name_in_queue: 'prep_qwarn_queue' }[c] || 'prep_qwarn_other')).join(', ');
            msg += ' ' + this.t('toast_prep_queue_warn', warn.length, why.toLowerCase());
            this._prepQwIds = warn.map(x => x.draft);
            this.prepConfirm = 'qw:' + this._prepQwIds.join(',');
            clearTimeout(this._prepQwTimer);
            this._prepQwTimer = setTimeout(() => { if (String(this.prepConfirm).startsWith('qw:')) this.prepConfirm = ''; }, 8000);
          }
          this.toast(msg, ((sk || warn.length) && !d.done && !d.waiting) ? 'warn' : 'success');
          this.fetchState?.(true);
        }
      } finally {
        this.prepBulkBusy = '';
        this.prepFetch(true);
      }
    },
    async prepUnsend(j) {
      // neposílat do fronty sama po změření zrna (2.20.0-dev.1)
      if (await this.prepTaskRun('/api/v2/prep/bulk', { action: 'unsend', draft_ids: [j.draft] }, { action: 'unsend' })) this.prepFetch(true);
    },
    prepBonusesKept(ids, jobIds) {
      // bonusy vybraných zdrojů, které hromadný Preset / RF nezmění (nejsou vybrané samy) – počet do hlášení
      const sel = new Set(ids || []), jobs = new Set(jobIds || []);
      let n = 0;
      for (const r of (this.prep.items || [])) {
        if (!sel.has(r.id)) continue;
        for (const j of r.jobs || []) if (j.variant === 'extra' && !jobs.has(j.draft)) n++;
      }
      return n;
    },
    prepQueueJobs(jobs) {
      if (this.prepQueueArmed(jobs)) {             // druhé kliknutí po varování: odeslat i tak (jen úlohy s varováním)
        const ids = (this._prepQwIds || []).filter(id => jobs.some(j => j.draft === id));
        this.prepConfirm = '';
        clearTimeout(this._prepQwTimer);
        this.prepQueueDrafts(ids, 'warn');
        return;
      }
      this.prepQueueDrafts(jobs.map(j => j.draft), jobs.some(j => j.k === 'review'));
    },
    prepQueueRow(row) { this.prepQueueJobs(this.prepRowQueue(row)); },
    // Do fronty z lišty výběru (2.16.0-dev.15, R13): úlohy Zkontrolovat se dřív tiše přeskočily – teď se nabídne
    // „Jen připravené“ nebo „Přesto do fronty“ (mírné důvody, např. chybí čeština; bez presetu nikdy)
    prepQueueSel() {
      const rows = this.prepSelJobRows;
      if (this.prepQueueArmed(rows)) { this.prepQueueJobs(rows); return; }      // druhé kliknutí po varování (2.16.0-dev.31)
      this.prepQueueAskFor(rows, '');
    },
    // from = '' lišta výběru, jinak klíč řádku série nebo seriálu, pod kterým se dotaz ukáže (2.19.0-dev.4)
    prepQueueAskFor(rows, from) {
      const ready = rows.filter(j => j.k === 'ready').map(j => j.draft);
      const rev = rows.filter(j => j.k === 'review' && this.prepJobCanQueue(j));
      this.prepQueueAsk = null;
      if (!rev.length) { this.prepQueueDrafts(ready); return; }
      const why = [...new Set(rev.flatMap(j => (j.reasons || []).map(r => this.prepReasonText(r))))].slice(0, 3).join(', ');
      this.prepQueueAsk = { ready, review: rev.map(j => j.draft), why, from, order: rows.map(j => j.draft) };
    },
    prepQueueAskGo(force) {
      const a = this.prepQueueAsk;
      this.prepQueueAsk = null;
      if (!a) return;
      if (!force) { this.prepQueueDrafts(a.ready); return; }
      const ids = new Set([...a.ready, ...a.review]);
      this.prepQueueDrafts((a.from ? a.order : this.prepSelJobRows.map(j => j.draft)).filter(d => ids.has(d)), true);
    },
    prepSelClear() { this.prepSel = []; this.prepSelJobs = []; },
    prepIntroDone() {
      // úvod Nových úloh už nezobrazovat (paměť prohlížeče); nápověda zůstane pod ikonou ?
      this.prepIntroOk = true;
      this.prepHelpOpen = false;
      try { localStorage.setItem('hb_prep_intro_ok', '1'); } catch (e) { /* bez paměti prohlížeče zůstane úvod vidět */ }
    },
    prepJobChecked(row, j) { return this.prepSelSet.has(row.id) || this.prepSelJobsSet.has(j.draft); },
    // Úlohy uvnitř zdroje (bonusy, verze 1080p …): Shift + kliknutí vybere úsek úloh téhož zdroje
    prepJobSelClick(row, j, ev) {
      const on = Boolean(ev && ev.target && ev.target.checked);
      const last = this.prepSelLastJob;
      let list = [j];
      if (ev && ev.shiftKey && last && last.row === row.id && last.draft !== j.draft) {
        const drafts = this.prepAllJobs(row).filter(x => x.kind === 'draft');
        const a = drafts.findIndex(x => x.draft === last.draft), b = drafts.findIndex(x => x.draft === j.draft);
        if (a >= 0 && b >= 0) {
          list = drafts.slice(Math.min(a, b), Math.max(a, b) + 1);
          try { window.getSelection()?.removeAllRanges(); } catch (e) { /* bez výběru textu */ }
        }
      }
      for (const x of list) if (this.prepJobChecked(row, x) !== on) this.prepToggleJob(row, x, on);
      this.prepSelLastJob = { row: row.id, draft: j.draft };
    },
    prepToggleJob(row, j, on) {
      if (!on && this.prepSel.includes(row.id)) {
        // zdroj byl vybraný celý: odškrtnutím jedné úlohy zůstanou vybrané ostatní úlohy zdroje
        this.prepSel = this.prepSel.filter(i => i !== row.id);
        const rest = (row.jobs || []).map(x => x.draft).filter(d => d !== j.draft);
        this.prepSelJobs = [...new Set([...this.prepSelJobs, ...rest])];
        return;
      }
      this.prepSelJobs = on ? [...new Set([...this.prepSelJobs, j.draft])] : this.prepSelJobs.filter(d => d !== j.draft);
    },
    // Výběr presetu přímo ve sloupci Preset (2.16.0-dev.11): oblíbené, presety HB Clusteru, presety z tabulky „Který
    // preset kdy“ a současný preset; „Další presety…“ ukáže v tom řádku všechny
    prepPresetMenu(j) {
      if (this.prepPresetAll[j.draft]) return this.edPresetGroups;
      // S10 (2.16.0-dev.16, REV-R1): společné skupiny se staví jednou (prepPresetMenuBase), pro řádek jen skupina
      // „současný preset“ – dřív se pro každou úlohu při každém překreslení procházely všechny presety
      const b = this.prepPresetMenuBase;
      const pk = j.preset_key || '';
      let g = b.cur.get(pk);
      if (g === undefined) {
        g = (pk && b.byKey[pk] && !b.seen.has(pk))
          ? b.groups.concat([{ label: this.t('prep_preset_grp_cur'), items: [b.byKey[pk]] }])
          : b.groups;
        b.cur.set(pk, g);
      }
      return g;
    },
    async prepJobPreset(j, ev) {
      const v = ev && ev.target ? ev.target.value : '';
      if (v === '__more') {
        this.prepPresetAll = { ...this.prepPresetAll, [j.draft]: true };
        if (ev && ev.target) ev.target.value = this.prepPresetVal(j);
        return;
      }
      if (!v || v === '__hold' || (v === j.preset_key && !this.prepMeasuring(j)) || this.prepBulkBusy) { if (ev && ev.target) ev.target.value = this.prepPresetVal(j); return; }
      this.prepBulkBusy = 'preset';
      try {
        const rec = v === '__rec';                                     // zpátky na doporučený: úloha znovu z výchozího presetu a pravidel stop
        const d = await this.prepPost('/api/v2/prep/bulk', { action: 'preset', draft_ids: [j.draft], value: rec ? '' : v });
        if (d) this.toast(this.t(rec ? 'toast_prep_rec' : 'toast_prep_bulk_preset', d.done || 0), d.done ? 'success' : 'warn');
        if (ev && ev.target) ev.target.value = this.prepPresetVal(j);
      } finally {
        this.prepBulkBusy = '';
        this.prepFetch(true);
      }
    },
    // Preset, který by vybral Manager (2.20.0-dev.16) – nabízí se u úlohy, které ho uživatel změnil nebo kterou upravil
    prepRecText(r) { return r && r.name ? this.t('prep_preset_rec', r.name) : this.t('prep_preset_rec0'); },
    // má série nebo seriál co vracet? I když preset dílům dal uživatel v záhlaví série (platí pak i pro díly načtené později)
    prepGroupRec(g) { return g.rows.some(r => this.prepAllJobs(r).some(j => j.kind === 'draft' && (j.rec || (j.preset_why || {}).reason === 'series'))); },
    ppIsFav(key) { return Boolean(((this.state.settings && this.state.settings.prep_preset_favs) || {})[key]); },
    ppToggleFav(key) {
      const f = { ...((this.state.settings && this.state.settings.prep_preset_favs) || {}) };
      if (f[key]) delete f[key]; else f[key] = 1;
      this.setPrepSetting('prep_preset_favs', f);
    },
    prepEpCode(s, e) { return 'S' + String(Number(s) || 0).padStart(2, '0') + 'E' + String(Number(e) || 0).padStart(2, '0'); },
    // Seriál na disku (2.16.0-dev.11): přepnout Film / Seriál, název, rok, série, první díl, číslo dílu, Preset dílů
    prepSerSet(body, confirmKey) {
      const src = this.prepDetail.src;
      if (!src) return;
      this.prepTlPost('/api/v2/prep/titles/' + src.id + '/series', body, confirmKey || '').then(d => {
        if (!d && this.prepDetail.src) this.prepDetail.src = { ...this.prepDetail.src };
      });
    },
    // ---------------------------------------------------------------- RF jezdcem (2.16.0-dev.17, N3)
    rfPopOpen(ev, where) {
      // okénko s posuvníkem a číslem nad tlačítkem RF (lišta výběru, detail zdroje); u různých hodnot ukáže rozsah
      const src = this.prepDetail.src;
      const jobs = where === 'detail' ? this.prepFilmJobs((src && src.jobs) || []) : this.prepSelJobRows;
      const vals = where === 'detail' ? this.prepDetailVals(src) : this.prepSelVals;
      const rfs = jobs.map(j => Number(j.rf)).filter(Number.isFinite);
      const lo = rfs.length ? Math.min(...rfs) : null, hi = rfs.length ? Math.max(...rfs) : null;
      const mixed = vals.rf === '*' && lo !== null ? (this.prepRfFmt(lo) + '–' + this.prepRfFmt(hi)) : '';
      const v = vals.rf !== '' && vals.rf !== '*' ? Number(vals.rf) : (lo !== null ? Math.round((lo + hi)) / 2 : 20);
      const r = ev && ev.currentTarget && ev.currentTarget.getBoundingClientRect ? ev.currentTarget.getBoundingClientRect() : null;
      const w = Math.min(window.innerWidth - 16, 352);
      const x = r ? Math.min(Math.max(8 + w / 2, r.left + r.width / 2), window.innerWidth - 8 - w / 2) : window.innerWidth / 2;
      this.rfPop = { open: true, where, v, v0: v, mixed, n: jobs.length, x: Math.round(x), y: r ? Math.round(r.top) : 200 };
    },
    rfPopClose() { this.rfPop.open = false; },
    rfPopApply() {
      const v = Number(this.rfPop.v);
      if (!Number.isFinite(v) || v < 0 || v > 51) return;
      const scope = this.rfPop.where === 'detail' ? this.prepDetailScope(this.prepDetail.src) : undefined;
      this.rfPop.open = false;
      this.prepBulk('rf', v, scope);
    },
    rfPopStep(d) { this.rfPop.v = Math.min(51, Math.max(0, Math.round((Number(this.rfPop.v) + d) * 2) / 2)); },
    prepRfFmt(q) { const s = String(Number(q)); return this.uiLang === 'cs' ? s.replace('.', ',') : s; },
    prepRfText(vals) { return vals.rf === '*' ? this.t('prep_rf_mixed') : (vals.rf !== '' ? 'RF ' + this.prepRfFmt(vals.rf) : 'RF…'); },
    // ---------------------------------------------------------------- Upravit vybrané (2.16.0-dev.17, N1)
    async meOpen(scope) {
      const ids = (scope && scope.drafts) ? scope.drafts.slice() : this.prepSelJobIds.slice();
      if (!ids.length) return;
      this.me = { open: true, loading: true, busy: false, error: '', ids, n: ids.length, f: {}, addons: {}, reviewed: 0, names: [],
                  set: {}, group: this.meGroupOf(ids), remember: false };
      this.pushModalHistory();
      if (!this.edOpts) this.edLoadOpts();
      if (!this.presets.loaded) this.presetsLoad();
      const res = await this.edPost('/api/v2/prep/multi', { draft_ids: ids }, 60000);
      if (!this.me.open) return;
      this.me.loading = false;
      if (!res.ok) { this.me.error = this.edErrText(res.d.error || res.d.detail); return; }
      Object.assign(this.me, { ids: res.d.ids, n: res.d.n, f: res.d.fields || {}, addons: res.d.addons || {}, reviewed: res.d.reviewed || 0,
                               names: res.d.names || [] });
      this.me.remember = Boolean(this.me.group);
    },
    meGroupOf(ids) {
      // výběr = všechny úlohy jedné série (díly ze souborů) nebo jednoho disku se seriálem → nabídnout „zapamatovat“
      const want = new Set(ids);
      for (const e of this.prepView) {
        const rows = e.type === 'series' ? e.rows : [e.row];
        const jobs = rows.flatMap(r => r.jobs || []).filter(j => ['ready', 'review'].includes(j.k));
        if (!jobs.length || jobs.length !== want.size || !jobs.every(j => want.has(j.draft))) continue;
        if (e.type === 'series') return { kind: 'season', show: e.show, season: e.season, label: this.prepSeriesLabel(e.show, e.season) };
        const ser = e.row.tsum && e.row.tsum.series;
        if (ser) return { kind: 'disc', sid: e.row.id, show: ser.show, season: ser.season, label: this.prepSeriesLabel(ser.show, ser.season) };
      }
      for (const e of this.prepRows) {                       // všechny série seriálu (2.19.0-dev.4)
        if (e.type !== 'show') continue;
        const jobs = e.rows.flatMap(r => r.jobs || []).filter(j => ['ready', 'review'].includes(j.k));
        if (jobs.length === want.size && jobs.every(j => want.has(j.draft))) return { kind: 'show', show: e.show, season: null, label: e.show };
      }
      return null;
    },
    prepSeriesLabel(show, season) { return season == null ? String(show || '') : this.t('me_series_lbl', show, season); },
    meVal(k) { return k in this.me.set ? this.me.set[k] : ((this.me.f[k] || {}).mixed ? '' : (this.me.f[k] || {}).v); },
    meMixed(k) { return Boolean((this.me.f[k] || {}).mixed) && !(k in this.me.set); },
    meTouched(k) { return k in this.me.set; },
    meSetVal(k, v) {
      // výběr „různé – beze změny“ (prázdná hodnota u různých) = pole se neuloží
      const f = this.me.f[k] || {};
      const s = { ...this.me.set };
      if ((v === '' && f.mixed) || (!f.mixed && String(v) === String(f.v))) delete s[k]; else s[k] = v;
      this.me.set = s;
    },
    meUnset(k) { const s = { ...this.me.set }; delete s[k]; this.me.set = s; },
    meStateText(k) {
      const f = this.me.f[k] || {};
      if (this.meTouched(k)) return this.t('me_will_change', this.meChangeCount(k));
      return f.mixed ? this.t('me_mixed_keep') : this.t('me_same_all');
    },
    meChangeCount(k) {
      // kolik úloh se opravdu změní (úlohy, které novou hodnotu už mají, se nepočítají)
      const f = this.me.f[k] || {}, v = this.me.set[k];
      const same = (a, b) => (k === 'quality' ? Number(a) === Number(b) : String(a) === String(b));
      let n = 0;
      for (const [val, c] of Object.entries(f.n || {})) if (!same(val, v)) n += c;
      return n;
    },
    meMixedHint(k) {
      // u různých hodnot: kolik úloh má co (popisek)
      const f = this.me.f[k] || {};
      return Object.entries(f.n || {}).map(([v, n]) => this.meValLabel(k, v) + ' ×' + n).join(' · ');
    },
    meValLabel(k, v) {
      const s = String(v == null ? '' : v);
      if (k === 'preset') { const p = (this.presets.items || []).find(x => x.key === s); return p ? p.name : (s || this.t('me_none')); }
      if (k === 'quality') return s === 'bitrate' ? this.t('me_bitrate') : 'RF ' + this.prepRfFmt(s);
      if (k === 'maxres') return s ? s + 'p' : this.t('me_res_source');
      if (['deint', 'denoise', 'sharpen'].includes(k)) {
        if (s === 'off') return this.t('ed_off');
        const [fl, pr, tu] = s.split(':');
        const name = { bwdif: 'Bwdif', yadif: 'Yadif', decomb: 'Decomb', nlmeans: 'NLMeans', hqdn3d: 'HQDN3D', bm3d: 'BM3D', unsharp: 'Unsharp', lapsharp: 'LapSharp' }[fl] || fl;
        // předvolby jako v editoru: odstranění prokládání podle Nastavení (Výchozí, Bob…), ostatní z HandBrakeCLI
        const pl = k === 'deint' ? ((this.deintPresetOpts(fl).find(o => o.k === pr) || {}).label || pr)
          : ((this.edFilterList(fl).find(o => o.key === pr) || {}).name || pr);
        const tl = tu && tu !== 'none' ? ((this.edFilterList(fl + '_tune').find(o => o.key === tu) || {}).name || tu) : '';
        return name + (pl ? ' · ' + pl : '') + (tl ? ' · ' + tl : '');
      }
      if (k === 'crop') return this.t('me_crop_' + s);
      if (k === 'deband') return this.t({ off: 'ed_off', default: 'ed_default', custom: 'ed_custom' }[s] || 'ed_off');
      return s;
    },
    meAddonVal(k) { const sv = this.me.set['ad_' + k]; return sv !== undefined ? sv : ((this.me.addons[k] || {}).mixed ? '' : 'keep'); },
    meSetAddon(k, v) { const s = { ...this.me.set }; if (v === '' || v === 'keep') delete s['ad_' + k]; else s['ad_' + k] = v; this.me.set = s; },
    meAddonNow(k) {
      // současný stav doplňku u vybraných úloh (text u „beze změny“)
      const a = this.me.addons[k] || {};
      if (a.mixed) return this.t('me_mixed');
      const v = a.v;
      const txt = k === 'dts' ? this.t(v === 'merge' ? 'me_dts_merge' : 'me_dts_keep') : this.t(v ? 'me_on' : 'me_off');
      return txt + (a.o && a.o !== 'mixed' ? ' · ' + this.t('orig_' + a.o) : '');
    },
    async meApply() {
      // uloží jen pole, na která uživatel sáhl; Zapamatovat = i pro díly načtené později (série / seriál)
      const me = this.me;
      if (!this.meChanged.length || me.busy || this.prepBulkBusy) return;
      me.busy = true;
      const body = { draft_ids: me.ids, set: { ...me.set } };
      if (me.remember && me.group) body.remember = { show: me.group.show, season: me.group.season == null ? null : me.group.season };
      const grp = me.group;
      // 2.17.0-dev.4: běží na pozadí – okno se zavře hned po spuštění, průběh je v liště výběru
      this.prepBulkBusy = 'multi';
      let d = null;
      try {
        const run = this.prepTaskRun('/api/v2/prep/multi/apply', body, { action: 'multi' }, false);
        await this.$nextTick();
        if (this._prepTaskWait) { me.open = false; this.prepDetailReturn(); }
        d = await run;
      } finally {
        me.busy = false;
        this.prepBulkBusy = '';
      }
      if (!d) return;
      if (!d.ok) { this.toast(this.edErrText(d.error || d.detail), 'error'); return; }
      const sk = new Set((d.skipped || []).map(x => x.draft)).size;
      this.toast(this.t('me_saved_n', d.done || 0) + (d.remembered && grp ? ' · ' + this.t('me_remembered', grp.label) : ''),
        sk ? 'warn' : 'success');
      if (sk) this.toast(this.t('me_skipped_n', sk), 'warn');
      if (me.open) { me.open = false; this.prepDetailReturn(); }
      this.prepFetch(true);
      this.fetchState?.(true);
    },
    meClose() { this.me.open = false; this.prepDetailReturn(); },
    againClose() { this.again.open = false; this.prepDetailReturn(); },
    // 2.16.0-dev.17 (N1): zapamatované nastavení série / disku se seriálem (Upravit vybrané → Zapamatovat)
    prepGroupKey(show) { return String(show || '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim().slice(0, 200); },
    prepGroupOpts(show, season) {
      // zapamatované nastavení dílů: celý seriál („*“) a přes něj série (jako Manager – job_editor.group_opts_for)
      const m = ((this.state.settings && this.state.settings.prep_group_opts) || {})[this.prepGroupKey(show)];
      if (!m) return null;
      const o = { ...(m['*'] || {}), ...((season != null && m[String(season)]) || {}) };
      return Object.keys(o).length ? o : null;
    },
    async prepGroupForget(show, season) {
      const d = await this.prepPost('/api/v2/prep/group/forget', { show, season: season == null ? null : Number(season) });
      if (d) this.toast(this.t('toast_group_forgot'), 'success');
      this.fetchState?.(true);
      this.prepFetch(true);
    },
    prepGroupChips(o) {
      const out = [];
      if (!o) return out;
      if (o.preset) { const p = (this.presets.items || []).find(x => x.key === o.preset); out.push(p ? p.name : o.preset); }
      if (o.quality != null && o.quality !== '') out.push('RF ' + this.prepRfFmt(o.quality));
      if (o.enc_preset) out.push(o.enc_preset);
      for (const k of ['deint', 'denoise', 'deband', 'sharpen']) if (o[k]) out.push(o[k] === 'off' || k === 'deband' ? this.t('me_f_' + k) + ': ' + this.meValLabel(k, o[k]) : this.meValLabel(k, o[k]));
      if (o.crop) out.push(this.t('me_f_crop') + ': ' + this.meValLabel('crop', o.crop));
      if (o.maxres !== undefined) out.push(this.meValLabel('maxres', o.maxres));
      if (o.rules) out.push(o.rules === 'hb' ? this.t('me_rules_hb') : this.t('me_f_rules'));
      for (const k of ME_ADDONS) if (o['ad_' + k]) out.push(this.t('ed_addon_' + k) + ': ' + this.t(o['ad_' + k] === 'on' ? 'me_on' : (o['ad_' + k] === 'off' ? 'me_off' : 'me_ad_inherit')));
      if (o.reviewed) out.push(this.t('me_f_reviewed'));
      return out;
    },
    prepGroupEdit(rows) {
      const drafts = (rows || []).flatMap(r => r.jobs || []).filter(j => ['ready', 'review'].includes(j.k)).map(j => j.draft);
      if (drafts.length) this.meOpen({ drafts });
    },
    meWhat() {
      // co se upravuje: zdroje vybraných úloh (seriál s počtem dílů, film, bonusy) – místo dlouhých názvů souborů
      const ids = new Set(this.me.ids || []), out = [];
      const seen = new Map();
      for (const r of (this.prep.items || [])) {
        const js = (r.jobs || []).filter(j => ids.has(j.draft));
        if (!js.length) continue;
        const f = r.film || {};
        const show = (r.tsum && r.tsum.series && r.tsum.series.show) || (f.show && f.ep_label ? f.show : '');
        const key = show ? 's:' + show : 'r:' + r.id;
        const eps = js.filter(j => j.variant === 'episode' || (f.ep_label && j.variant === 'main')).length;
        const cur = seen.get(key) || { name: show || f.title || r.name, eps: 0, other: 0 };
        cur.eps += eps;
        cur.other += js.length - eps;
        seen.set(key, cur);
      }
      for (const v of seen.values()) out.push(v.name + (v.eps ? ' – ' + this.t('me_n_eps', v.eps) : '') + (v.other && v.eps ? ' + ' + v.other : ''));
      return out.join(' · ');
    },
    meSetRules(v) { const s = { ...this.me.set }; if (v) s.rules = v; else delete s.rules; this.me.set = s; },
    meSetReviewed(on) { const s = { ...this.me.set }; if (on) s.reviewed = true; else delete s.reviewed; this.me.set = s; },
    meFilterOpts(k) {
      // nabídky polí Upravit vybrané (filtry jako v editoru úlohy; současné hodnoty, které v nabídce nejsou, se přidají)
      let out = [];
      if (k === 'deint') out = ['off', ...['bwdif', 'yadif', 'decomb'].flatMap(f => this.deintPresetOpts(f).map(o => f + ':' + o.k))];
      else if (k === 'denoise') out = ['off', ...['ultralight', 'light', 'medium', 'strong'].map(x => 'nlmeans:' + x + ':none'), ...['ultralight', 'light', 'medium', 'strong'].map(x => 'hqdn3d:' + x),
                                       ...this.edFilterList('bm3d').filter(f => f.key !== 'custom').map(f => 'bm3d:' + f.key)];      // BM3D (HandBrake 1.12, 2.17.0-dev.2)
      else if (k === 'deband') out = ['off', ...(this.edHas112('deband') ? ['default'] : [])];
      else if (k === 'sharpen') out = ['off', ...['ultralight', 'light', 'medium', 'strong', 'stronger'].map(x => 'unsharp:' + x), ...['ultralight', 'light', 'medium', 'strong', 'stronger'].map(x => 'lapsharp:' + x)];
      else if (k === 'crop') out = ['auto', 'loose', 'none'];
      else if (k === 'maxres') out = ['', '2160', '1440', '1080', '720', '576', '480'];
      for (const v of Object.keys(((this.me.f[k] || {}).n) || {})) if (!out.includes(v)) out.push(v);
      return out;
    },
    meRfMid() {
      const r = (this.me.f.quality || {}).range;
      return r ? Math.round(r[0] + r[1]) / 2 : 20;
    },
    meSetRfSlider(x) { this.meSetVal('quality', Math.round((RF_POP_MIN + RF_POP_MAX - Number(x)) * 2) / 2); },
    prepAgainState(j) {
      // stav dílu v okně Převést znovu: převedeno, ve frontě (#), připraveno …
      if (j.k === 'done') return this.t('again_st_done');
      if (j.k === 'queued') return this.t('again_st_queued') + (j.job ? ' #' + j.job : '');
      return this.t('prep_state_' + (j.k || 'ready'));
    },
    // ---------------------------------------------------------------- Převést znovu u disku se seriálem (2.16.0-dev.17, N1)
    againOpen(row) {
      const ser = row && row.tsum && row.tsum.series;
      if (!ser) { this.edOpenDraft(row, { isNew: true }); return; }
      // díly a bonusy disku podle úloh zdroje – odeslané a převedené (sent) i rozpracované (jobs); každý titul jednou,
      // rozpracovaná úloha má přednost (Převést znovu ho přeskočí – už je připravený). Výchozí výběr = odeslané
      // a převedené díly bez rozpracované úlohy.
      const by = new Map();
      for (const j of (row.sent || [])) if (['episode', 'extra'].includes(j.variant)) by.set(j.key || String(j.title), j);
      for (const j of (row.jobs || [])) if (['episode', 'extra'].includes(j.variant)) by.set(j.key || String(j.title), j);
      const eps = [...by.values()].sort((a, b) => (a.variant === b.variant ? 0 : (a.variant === 'episode' ? -1 : 1))
        || (((a.episode || {}).e || 0) - ((b.episode || {}).e || 0)) || (Number(a.title || 0) - Number(b.title || 0)));
      this.again = { open: true, src: row, items: eps, busy: false,
                     sel: eps.filter(j => j.variant === 'episode' && ['queued', 'done', 'failed'].includes(j.k)).map(j => j.key || String(j.title)) };
      this.pushModalHistory();
    },
    async againGo() {
      const a = this.again;
      if (!a.open || a.busy || !a.sel.length) return;
      a.busy = true;
      const r = await this.edPost('/api/v2/prep/titles/' + a.src.id + '/again', { keys: a.sel }, 300000);
      a.busy = false;
      if (!r.ok) { this.toast(this.edErrText(r.d.error || r.d.detail), 'error'); return; }
      const sk = r.d.skipped || [];
      this.toast(this.t('again_done', r.d.done || 0), r.d.done ? 'success' : 'warn');
      const ex = sk.filter(x => x.why === 'exists').length, sc = sk.filter(x => x.why === 'scanning').length;
      if (ex) this.toast(this.t('again_exists', ex), 'info');
      if (sc) this.toast(this.t('again_scanning', sc), 'warn');
      a.open = false;
      this.prepDetailReturn();
      this.prepFetch(true);
    },
    // ---------------------------------------------------------------- okno presetu (2.16.0-dev.17, R14)
    async ppxOpen(p) {
      if (!p) return;
      this.ppx = { open: true, key: p.key, p, addons: {}, mode: 'settings', rules: null, saved: '', dirty: {}, ask: false, busy: false };
      this.pushModalHistory();
      const r = await this.apiFetch('/api/v2/presets/item?key=' + encodeURIComponent(p.key), { cache: 'no-store' }, 30000).catch(() => null);
      const d = r && r.ok ? await r.json().catch(() => ({})) : {};
      if (!this.ppx.open || this.ppx.key !== p.key) return;
      const hbc = ((d.preset || {}).HBCluster) || {};
      this.ppx.addons = { ...(hbc.addons || {}) };
      const ru = hbc.rules || {};
      this.ppx.mode = ['custom', 'hb'].includes(ru.mode) ? ru.mode : 'settings';
      this.ppx.rules = ru.mode === 'custom' ? { ...this.prepRules, ...ru } : JSON.parse(JSON.stringify(this.prepRules || {}));
    },
    ppxAddon(k) { return this.ppx.addons[k] === undefined ? 'settings' : String(this.ppx.addons[k]); },
    ppxSetAddon(k, v) {
      const a = { ...this.ppx.addons };
      if (v === 'settings') delete a[k]; else a[k] = (k === 'dts' ? v : v === 'true');
      this.ppx.addons = a;
      this.ppxSave('addons');
    },
    ppxSetMode(m) { this.ppx.mode = m; this.ppx.ask = false; this.ppxSave('rules'); },
    ppxSetRule(k, v) {
      this.ppx.rules = { ...this.ppx.rules, [k]: v };
      // jazyky a pořadí zvuku: nabídnout změnu i v ostatních presetech (bod 8.33, 2.16.0-dev.24); zpátky jako Nastavení = není co
      if (PPX_SHARED.includes(k)) {
        const was = this.ppx.ask;
        this.ppx.ask = this.ppxLangsDiffer();
        // v nízkém okně je otázka pod okrajem – posunout, aby byla vidět
        if (this.ppx.ask && !was) this.$nextTick(() => { const e = document.querySelector('[data-ppx-share]'); if (e) e.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); });
      }
      this.ppxSave('rules');
    },
    ppxLangsDiffer() {
      const a = this.ppx.rules || {}, b = this.prepRules;
      const n = (r, k) => JSON.stringify(k === 'langs' ? (r.langs || []) : (r[k] || { others: 'drop', audio_order: 'quality' }[k]));
      return PPX_SHARED.some(k => (k !== 'others' || (a.langs || []).length) && n(a, k) !== n(b, k));
    },
    ppxSave(what) {
      // ukládá se hned (krátká pauza – víc kliknutí za sebou = jeden zápis); platí pro nové úlohy a Vrátit výchozí
      const x = this.ppx;
      x.saved = '';
      x.dirty = { ...(x.dirty || {}), [what]: true };
      clearTimeout(this._ppxTimer);
      this._ppxTimer = setTimeout(() => this.ppxSaveNow(x), 350);
    },
    async ppxSaveNow(x) {
      clearTimeout(this._ppxTimer);
      const key = x.key, dirty = x.dirty || {};
      x.dirty = {};
      if (!dirty.addons && !dirty.rules) return true;
      const body = { key };
      if (dirty.addons) body.addons = { ...x.addons };
      if (dirty.rules) body.rules = x.mode === 'custom' ? { mode: 'custom', ...(x.rules || {}) } : { mode: x.mode };
      const r = await this.edPost('/api/v2/presets/opts', body, 30000);
      this._ppxSeq = (this._ppxSeq || 0) + 1;
      if (!r.ok) { if (this.ppx.key === key) this.toast(this.t('ppx_err_save', this.edErrText(r.d.error || r.d.detail)), 'error'); return false; }
      if (this.ppx.key === key) this.ppx.saved = 'ok';
      this.ppxMarkOwn(key, r.d);
      return true;
    },
    ppxMarkOwn(key, d) {
      // tečka u ozubeného kolečka a „vlastní jazyky má …“ bez nového načtení seznamu presetů
      const own = new Set(d.own_langs || []);
      for (const p of this.presets.items || []) {
        if (p.key === key) p.hbc_set = Boolean(d.opts && Object.keys(d.opts).length);
        if (d.own_langs) p.own_langs = own.has(p.key);
      }
    },
    async ppxShareAll() {
      // „Ve všech presetech“: uložit, co je v okně, a pak převzít do Nastavení a do vlastních pravidel ostatních presetů
      const x = this.ppx;
      if (x.busy) return;
      x.busy = true;
      const r = await this.ppxSaveNow(x) ? await this.edPost('/api/v2/presets/share_langs', { key: x.key }, 30000) : null;
      x.busy = false;
      if (!r) return;
      if (!r.ok) { this.toast(this.t('ppx_err_save', this.edErrText(r.d.error || r.d.detail)), 'error'); return; }
      if (this.state.settings) this.state.settings.prep_track_rules = r.d.rules;
      this._settingsSnapMerge({ prep_track_rules: r.d.rules });
      this.ppxMarkOwn(x.key, r.d);
      const ru = (r.d.opts || {}).rules || {};
      x.ask = false;
      x.saved = 'ok';
      x.mode = ['custom', 'hb'].includes(ru.mode) ? ru.mode : 'settings';
      x.rules = ru.mode === 'custom' ? { ...this.prepRules, ...ru } : JSON.parse(JSON.stringify(this.prepRules || {}));
      this.toast(this.t('ppx_share_done'), 'success');
      this.presetsLoad();
    },
    ppxLangMove(i, d) {
      const l = (this.ppx.rules.langs || []).slice();
      const j = i + d;
      if (j < 0 || j >= l.length) return;
      [l[i], l[j]] = [l[j], l[i]];
      this.ppxSetRule('langs', l);
    },
    ppxLangRemove(i) { const l = (this.ppx.rules.langs || []).slice(); l.splice(i, 1); this.ppxSetRule('langs', l); },
    ppxLangAdd(ev) {
      const v = ev && ev.target ? ev.target.value : '';
      if (ev && ev.target) ev.target.value = '';
      if (!v || (this.ppx.rules.langs || []).includes(v)) return;
      this.ppxSetRule('langs', this.prepLangPut(this.ppx.rules.langs, v));
    },
    ppxSettingsVal(k) {
      // hodnota doplňku z Nastavení (text u „Podle Nastavení“)
      const st = this.state.settings || {};
      if (k === 'lpcm') return this.t(st.lpcm_passthru === false ? 'me_off' : 'me_on');
      if (k === 'dts') return this.t(st.dts_hd_mode === 'merge' ? 'me_dts_merge' : 'me_dts_keep');
      if (k === 'forced') return this.t(st.auto_extract_forced_subs === false ? 'me_off' : 'me_on');
      if (k === 'clean') return this.t(st.auto_clean_empty_subs === false ? 'me_off' : 'me_on');
      return '';
    },
    prepBulkPreset(ev, scope) {
      // 2.16.0-dev.15 (P8): výběr zůstane ukazovat zvolený preset (hodnota se po uložení vykreslí z úloh)
      const v = ev && ev.target ? ev.target.value : '';
      if (v && v !== '__hold') this.prepBulk('preset', v === '__rec' ? '' : v, scope);
    },
    prepBulkRf(ev, scope) {
      const v = ev && ev.target ? ev.target.value : '';
      if (v !== '') this.prepBulk('rf', Number(v), scope);
    },
    // Současný preset a RF úloh (P8): stejné u všech → hodnota, různé → „*“ (ukáže „různé“), žádné → ""
    prepScopeVals(jobs) {
      const ps = [...new Set((jobs || []).map(j => this.prepPresetVal(j)))];
      const rfs = [...new Set((jobs || []).map(j => (j.rf == null || this.prepMeasuring(j) ? '' : String(Number(j.rf)))))];
      return { preset: ps.length === 1 ? ps[0] : (ps.length ? '*' : ''), rf: rfs.length === 1 ? rfs[0] : (rfs.length ? '*' : '') };
    },
    prepFilmJobs(jobs) {
      // na co jde Preset / RF zdroje: film a jeho verze (bonusy jen vybrané samy – P11); zdroj jen s bonusy = všechny
      const f = (jobs || []).filter(j => j.variant !== 'extra');
      return f.length ? f : (jobs || []);
    },
    prepDetailVals(src) { return this.prepScopeVals(this.prepFilmJobs((src && src.jobs) || [])); },
    prepRfList(cur) {
      // RF po 0,5 a k tomu současná hodnota, když mezi nimi není (např. 19.3 z presetu)
      const out = this.prepRfOptions.slice();
      const c = Number(cur);
      if (cur !== '' && cur !== '*' && Number.isFinite(c) && !out.includes(c)) { out.push(c); out.sort((a, b) => a - b); }
      return out;
    },
    // Detail zdroje (2.16.0-dev.13, bod 8.45): stejné akce jako lišta výběru – na tento zdroj a všechny jeho úlohy
    prepDetailScope(src) { return { ids: src ? [src.id] : [], drafts: ((src && src.jobs) || []).map(j => j.draft) }; },
    // Do fronty u zdroje, který čeká na rozhodnutí o titulech disku (víc verzí filmu, díly, bonusový disk): Manager by
    // všechny úlohy přeskočil – tlačítko zašedne s vysvětlením (2.16.0-dev.15, REV-R7)
    prepSrcBlocked(src) {
      return ((src && src.state && src.state.reasons) || []).some(r => ['cuts', 'episodes', 'bonus_disc'].includes(r.code));
    },
    prepDetailQueue(src) {
      if (this.prepSrcBlocked(src)) { this.toast(this.t('prep_queue_blocked_tip'), 'warn'); return; }
      this.prepQueueJobs(((src && src.jobs) || []).filter(j => this.prepJobCanQueue(j)));
    },
    prepDetailRemove(src) {
      if (!src) return;
      if (this.prepConfirmRow !== src.id) { this.prepRemoveOne(src); return; }
      this.prepRemoveOne(src);
      this.prepDetail.open = false;
    },
    async prepSeriesPresetChange(g, ev, whole) {
      const v = ev && ev.target ? ev.target.value : '';
      if (v === '__hold') return;
      await this.prepSeriesSetPreset(g, v === '__rec' ? 'auto' : v, whole);          // auto = zapamatovaný preset pryč a všechny díly na doporučený
      if (v === '__rec') ev.target.value = this.prepSeriesPresetKey(g);
    },
    prepOpenSettings() {
      this.switchTab('settings');
      this.$nextTick(() => this.setSettingsSection('prep'));
    },
    // ---------------------------------------------------------------- Nastavení → Nové úlohy (2.16.0-dev.4)
    // Záložní AC3: pro každý jazyk / jen první jazyk / vypnuto. Nenastavená volba (auto, 2.16.0-dev.24) = pro každý jazyk,
    // bez vybraných jazyků jen pro první (prep_rules.ac3_scope_now); dřívější „ac3: off“ = vypnuto
    ac3ScopeOf(r) {
      if (['each', 'first', 'off'].includes((r || {}).ac3_scope)) return r.ac3_scope;
      return String((r || {}).ac3) === 'off' ? 'off' : ((r || {}).langs || []).length ? 'each' : 'first';
    },
    ac3ScopeText(r) { const s = this.ac3ScopeOf(r); return this.t(s === 'off' ? 'set_prep_ac3_off' : 'set_prep_ac3_scope_' + s); },
    setPrepSetting(key, val) {
      if (!this.state.settings) return;
      this.state.settings[key] = val;
      this.saveGlobalSettings();
    },
    setPrepRule(key, val, toastIt = true) {
      if (!this.state.settings) return;
      this.state.settings.prep_track_rules = { ...this.prepRules, [key]: val };
      this.saveGlobalSettings(toastIt);
    },
    prepRuleLangMove(i, d) {
      const l = (this.prepRules.langs || []).slice();
      const j = i + d;
      if (j < 0 || j >= l.length) return;
      [l[i], l[j]] = [l[j], l[i]];
      this.setPrepRule('langs', l);
    },
    prepRuleLangRemove(i) {
      const l = (this.prepRules.langs || []).slice();
      l.splice(i, 1);
      this.setPrepRule('langs', l);
    },
    prepRuleLangAdd(ev) {
      const v = ev && ev.target ? ev.target.value : '';
      if (ev && ev.target) ev.target.value = '';
      if (!v || (this.prepRules.langs || []).includes(v)) return;
      this.setPrepRule('langs', this.prepLangPut(this.prepRules.langs, v));
    },
    async setPrepNaming(key, val) {
      if (!this.state.settings) return;
      this.state.settings.prep_naming = { ...this.prepNaming, [key]: val };
      await this.saveGlobalSettings();
      this.prepNamingPreviewLoad();
    },
    async prepNamingPreviewLoad() {
      const st = this.state.settings || {};
      const d = await this.prepPost('/api/v2/prep/naming_preview', { naming: this.prepNaming,
        folder_tpl: st.prep_folder_tpl || '', episode_tpl: st.prep_episode_tpl || '', series_year: Boolean(st.prep_series_year) });
      this.prepNamingPreview = (d && d.items) || [];
      this.prepEpisodePreview = (d && d.episodes) || [];
    },
    async setPrepFolder(key, val) {
      // složka filmu a šablona jejího názvu (2.16.0-dev.6) – náhled názvů ukáže i složku
      if (!this.state.settings) return;
      this.state.settings[key] = val;
      await this.saveGlobalSettings();
      this.prepNamingPreviewLoad();
    },
    // ---------------------------------------------------------------- tituly disku (2.16.0-dev.5)
    prepTlByKey(k) { return ((this.prepTlist && this.prepTlist.titles) || []).find(x => x.key === k) || {}; },
    prepTlFilmName(id) {
      const f = ((this.prepTlist && this.prepTlist.films) || []).find(x => Number(x.id) === Number(id));
      return f ? (f.title + (f.year ? ` (${f.year})` : '')) : ('#' + id);
    },
    prepTlLabel(tt) {
      if (!tt || !tt.label) return '';
      const ser = this.prepTlist && this.prepTlist.series;
      if (ser && ser.on) {
        if (tt.role === 'episode') return this.t('prep_tl_lab_episode', this.prepEpCode(ser.season, tt.ep));
        if (tt.is_pa) return this.t('prep_tl_lab_playall');
        if (['main', 'cut', 'lang', 'part'].includes(tt.label)) return this.t('prep_tl_lab_extra');
      }
      if (this.prepTlist && this.prepTlist.bonus_of) {
        // bonusový disk: hlavní film na něm není – štítek bonus, Přehrát vše a skryté zůstanou
        if (tt.is_pa) return this.t('prep_tl_lab_playall');
        return this.t(['short', 'dup', 'trailer'].includes(tt.label) ? 'prep_tl_lab_' + tt.label : 'prep_tl_lab_bonus_disc');
      }
      return this.t('prep_tl_lab_' + tt.label);
    },
    prepTlLabelCls(tt) {
      const ser = this.prepTlist && this.prepTlist.series;
      if (ser && ser.on && tt && tt.role === 'episode') return 'border-slate-500 text-slate-100 bg-slate-800';
      if (ser && ser.on && tt && tt.is_pa) return 'border-sky-600/70 text-sky-200 bg-sky-950/40';
      const m = { main: 'border-amber-500/70 text-amber-200 bg-amber-950/40', cut: 'border-slate-500 text-slate-200 bg-slate-800',
        lang: 'border-slate-500 text-slate-200 bg-slate-800', playall: 'border-sky-600/70 text-sky-200 bg-sky-950/40',
        trailer: 'border-slate-600 text-slate-300 bg-slate-900', extra: 'border-emerald-600/70 text-emerald-200 bg-emerald-950/30' };
      return m[tt && tt.label] || 'border-slate-700 text-slate-400 bg-slate-900';
    },
    prepTlDelta(sec) {
      const v = Math.round(Math.abs(Number(sec || 0)));
      if (!v) return '';
      const h = Math.floor(v / 3600), m = Math.floor((v % 3600) / 60), x = v % 60;
      const txt = h ? `${h}:${String(m).padStart(2, '0')}:${String(x).padStart(2, '0')}` : `${m}:${String(x).padStart(2, '0')}`;
      return (Number(sec) > 0 ? '+' : '−') + txt;
    },
    prepTlDiff(tt) {
      const d = (tt && tt.diff) || {};
      if (!d.type || d.type === 'main' || (this.prepTlist && (this.prepTlist.bonus_of || (this.prepTlist.series && this.prepTlist.series.on)))) return '';
      if (d.type === 'part' && tt.label === 'part') return '';           // štítek „Část filmu“ už to říká
      if (d.type === 'other') return tt.label === 'extra' || tt.label === 'trailer' || tt.label === 'short' || tt.label === 'playall' ? '' : this.t('prep_tl_diff_other');
      return this.t('prep_tl_diff_' + d.type, this.prepTlDelta(d.delta));
    },
    prepTlName(tt) {
      if (tt.name) return tt.name;
      const o = tt.draft && tt.draft.out ? String(tt.draft.out).replace(/\.[^.]+$/, '') : '';
      return o || '';
    },
    prepTlInitVers() {
      const tl = this.prepTlist;
      if (!tl) return;
      const sig = this.prepDetail.id + ':' + (tl.versions || []).join(',');
      if (this._prepVersSig === sig) return;
      this._prepVersSig = sig;
      this.prepDetail.versSel = (tl.versions || []).filter(k => this.prepTlByKey(k).on);
    },
    prepTlVersToggle(k) {
      const l = this.prepDetail.versSel;
      this.prepDetail.versSel = l.includes(k) ? l.filter(x => x !== k) : [...l, k];
      this.prepDetail.confirm = '';
    },
    prepTlArmConfirm(key) {
      // nevratné: úloha s ručními úpravami se zahodí → druhé kliknutí do 4 s (requireTwoClickConfirm)
      this.prepDetail.confirm = key;
      clearTimeout(this._prepTlConfirmTimer);
      this._prepTlConfirmTimer = setTimeout(() => { if (this.prepDetail.confirm === key) this.prepDetail.confirm = ''; }, 4000);
    },
    async prepTlPost(url, body, confirmKey) {
      const src = this.prepDetail.src;
      if (!src || this.prepDetail.busy) return null;
      const confirm = Boolean(confirmKey && this.prepDetail.confirm === confirmKey);
      this.prepDetail.busy = true;
      try {
        const r = await this.apiFetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...body, confirm }) }, 60000);
        const d = await r.json().catch(() => ({}));
        if (r.status === 409 && d.error === 'confirm') {
          this.prepTlArmConfirm(confirmKey);
          return null;
        }
        if (!r.ok || d.ok === false) {
          const k = 'prep_tl_err_' + String(d.error || d.detail || 'failed');
          const msg = this.t(k);
          this.toast(msg === k ? this.t('toast_prep_failed') : msg, 'error');
          return null;
        }
        this.prepDetail.confirm = '';
        if (d.view && this.prepDetail.src && this.prepDetail.src.id === src.id) this.prepDetail.src = { ...this.prepDetail.src, tlist: d.view };
        this.prepFetch(true);
        return d;
      } finally {
        this.prepDetail.busy = false;
      }
    },
    prepTlToggle(tt, ev = null) {
      const src = this.prepDetail.src;
      if (!src) return;
      const on = !tt.on;
      // odškrtnutí úlohy s ručními úpravami chce druhé kliknutí (Manager vrátí „confirm“) – zaškrtávátko zůstane, jak bylo.
      // Prohlížeč ho ale přepnul sám a Vue ho při nezměněném stavu nevrátí → vrátit hned (2.16.0-dev.15, GUI-2.3.2b);
      // po úspěchu ho přepne nový stav ze serveru
      if (ev && ev.target) ev.target.checked = Boolean(tt.on);
      this.prepTlPost('/api/v2/prep/titles/' + src.id, { key: tt.key, on }, 'on:' + tt.key).then(d => {
        if (!d && this.prepDetail.src) this.prepDetail.src = { ...this.prepDetail.src };
      });
    },
    prepTlSet(tt, body) {
      const src = this.prepDetail.src;
      if (!src) return;
      this.prepTlPost('/api/v2/prep/titles/' + src.id, { key: tt.key, ...body }, 'set:' + tt.key);
    },
    prepTlPa(tt, pa, ev = null) {
      // Přehrát vše: celek / po scénách – přepínač se vrátí na uložený stav, dokud Manager změnu nepřijme
      // (u ruční úpravy chce druhé kliknutí; 2.16.0-dev.15, GUI-2.3.2a)
      if (ev && ev.target) {
        document.getElementsByName(ev.target.name).forEach(el => { el.checked = (el.value === (tt.pa === 'scenes' ? 'scenes' : 'whole')); });
      }
      this.prepTlSet(tt, { pa });
    },
    prepTlVersionsSave() {
      const src = this.prepDetail.src;
      if (!src) return;
      this.prepTlPost(`/api/v2/prep/titles/${src.id}/versions`, { keys: this.prepDetail.versSel }, 'versions');
    },
    prepTlBonusOf(v) {
      const src = this.prepDetail.src;
      if (!src) return;
      const id = v ? Number(v) : null;
      this.prepTlPost(`/api/v2/prep/titles/${src.id}/bonus_of`, { film_id: id }, 'bonus:' + (id || 0)).then(d => {
        if (!d && this.prepDetail.src) this.prepDetail.src = { ...this.prepDetail.src };   // výběr zpět na uložený stav
      });
    },
    prepTlEdit(tt) {
      const src = this.prepDetail.src;
      if (!src || !tt.draft) return;
      this.prepDetailLeave(src);
      this.edOpenDraft(src, { draft: tt.draft.id });
    },
    // ---------------------------------------------------------------- EDITOR ÚLOHY A PRESETY (2.16.0-dev.3)
    // Nová úloha ze zdroje (Nové úlohy) i čekající úloha ve frontě. Každou změnu pošle editor Manageru, ten úlohu
    // přepočítá stejně jako HandBrake GUI (rozměry, stopy, kodéry) a vrátí ji i s výsledným příkazem HandBrakeCLI.
    async edPost(url, body, timeoutMs = 60000) {
      const r = await this.apiFetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }, timeoutMs);
      const d = await r.json().catch(() => ({}));
      return { ok: Boolean(r.ok && d && d.ok !== false), status: r.status, d: d || {} };
    },
    async edLoadOpts(force = false) {
      if (this.edOpts && !force) return;
      const r = await this.apiFetch('/api/v2/editor/options', { cache: 'no-store' }, 60000);
      if (r.ok) this.edOpts = await r.json().catch(() => null);
    },
    async edLoadEnc(id) {
      const k = String(id || '');
      if (!k || this.edEnc[k]) return;
      this.edEnc = { ...this.edEnc, [k]: { presets: [], tunes: [], profiles: [], levels: [], loading: true } };
      const r = await this.apiFetch('/api/v2/editor/encoder?id=' + encodeURIComponent(k), { cache: 'no-store' }, 60000);
      const d = r.ok ? await r.json().catch(() => ({})) : {};
      this.edEnc = { ...this.edEnc, [k]: { presets: d.presets || [], tunes: d.tunes || [], profiles: d.profiles || [], levels: d.levels || [] } };
    },
    async presetsLoad() {
      const seq = this._ppxSeq || 0;
      const r = await this.apiFetch('/api/v2/presets', { cache: 'no-store' }, 30000);
      if (!r.ok) return;
      const d = await r.json().catch(() => ({}));
      if (seq !== (this._ppxSeq || 0)) return this.presetsLoad();      // výjimky presetu se mezitím uložily – seznam je starší
      this.presets.items = Array.isArray(d.items) ? d.items : [];
      this.presets.builtin = d.builtin || {};
      this.presets.def = d.default || 'auto';
      this.presets.interlaceAuto = Boolean(d.interlace_auto);
      this.presets.hbVersion = d.hb_version || '';
      this.presets.loaded = true;
      clearTimeout(this._presetsTimer);
      if (this.presets.builtin.loading && (this.pp.open || this.ed.open)) this._presetsTimer = setTimeout(() => this.presetsLoad(), 4000);
    },
    edApply(m, keepTask = false) {
      if (!m || !m.item) return;
      const ed = this.ed;
      // název úlohy a titulky ze souboru: přepočet je dřív nevracel (2.16.0-dev.15, GUI-2.1.3) – kdyby chyběly, ponechat
      const prevM = ed.m;
      if (prevM && prevM !== m && prevM.mode === m.mode && String(prevM.id) === String(m.id)) {
        if (!(m.job && m.job.name) && prevM.job) m.job = { ...prevM.job, ...(m.job || {}), name: (prevM.job || {}).name };
        if (m.srt_files === undefined && prevM.srt_files !== undefined) m.srt_files = prevM.srt_files;
      }
      ed.m = m;
      if (!keepTask) {
        ed.task = JSON.parse(JSON.stringify(m.item.Task || {}));
        // 2.17.0-dev.16: do názvu, který uživatel právě píše, nesahat – Manager vrací název uklizený (bez mezery a tečky
        // na konci) a mezera mizela pod rukama; uklidí se po odchodu z pole (edNameBlur)
        const el = document.activeElement;
        if (!(el && el.name === 'ed_out_name' && prevM)) ed.outName = m.out_name || '';
      }
      ed.presetKey = m.preset_key || '';
      ed.dtsMode = ((m.item.HBCluster || {}).dts_hd_mode) || m.dts_setting || 'keep_both';
      if (!keepTask) ed.addonsSet = { ...((m.addons_set) || {}) };      // ruční volby doplňků HB Clusteru (2.16.0-dev.14)
      if ((m.mode === 'job' || m.mode === 'copy') && m.token) ed.token = m.token;
      if (['copy', 'job'].includes(m.mode) && Array.isArray(m.checks)) ed.checks = m.checks;      // kontroly přijdou s každým přepočtem
      const enc = ed.task && ed.task.VideoEncoder && ed.task.VideoEncoder.ShortName;
      if (enc) this.edLoadEnc(enc);
    },
    edReset(mode, id) {
      clearTimeout(this.ed.timer);
      clearInterval(this._edKeepTimer);
      Object.assign(this.ed, { sess: (this.ed.sess || 0) + 1, open: true, mode, id, token: '', loading: true, busy: false, error: '', m: null, task: null,
        outName: '', presetKey: '', dtsMode: '', dtsWas: {}, addonsSet: {}, rebuiltItem: null, tab: 'summary', seq: 0, changed: '', confirm: '',
        checks: [], lockLost: false, saving: false, cliCopied: false, srtSel: '', inflight: false, pending: false, queued: [], af: -1,
        // 2.16.0-dev.17 (N2): další varianta po Do fronty – needFork = první změna založí novou rozpracovanou úlohu,
        // forkOf = id varianty, která ještě není ve frontě; název podle rozdílu proti první odeslané úloze (qTask)
        needFork: false, forkOf: 0, againId: 0, touched: false, qTask: null, qBase: '', nameManual: false, closeAsk: false, closeNoAsk: false,
        save: { open: false, name: '', desc: '', replace: false, busy: false },
        // 2.16.0-dev.17 (N4): náhled výchozí Po převodu, kliknutí nebo podržení = Původní
        fr: { state: '', key: '', frames: [], i: 0, svc: null, err: '', mode: 'result', zoom: 'fit', big: null, alt: null, bigBusy: false, hold: false, drag: false, full: false, real: false, tryBusy: null, tryErr: '', tries: { sig: '', v: {} }, tryAll: -1 } });
      clearTimeout(this._edFrTimer);
      clearTimeout(this._edBigTimer);
      this._edSentSeq = 0;           // nový editor: nic neodeslaného (zavření bez úprav úlohu nemění – 2.16.0-dev.4)
    },
    async edOpenDraft(row, opts = {}) {
      if (!row || row.status !== 'ready') return;
      this.edReset('draft', 0);
      const sess = this.ed.sess;
      this.pushModalHistory();
      const pre = Promise.all([this.edLoadOpts(), this.presets.loaded ? null : this.presetsLoad()]);
      const body = { source_id: row.id };
      if (opts.title != null) body.title = Number(opts.title);
      if (opts.isNew) body.new = true;
      if (opts.draft) body.draft_id = Number(opts.draft);          // konkrétní úloha zdroje (např. verze 1080p)
      const res = await this.edPost('/api/v2/prep/draft', body, 180000);
      await pre;
      if (!this.ed.open || this.ed.sess !== sess) {
        // zavřeno ještě během načítání: nová úloha z Převést znovu by zůstala v Přípravě (2.18.0-dev.3)
        if (opts.isNew && res.ok) { await this.edPost(`/api/v2/prep/draft/${res.d.id}/discard`, {}, 30000); this.prepFetch(true); }
        return;
      }
      this.ed.loading = false;
      if (!res.ok) { this.ed.error = this.edErrText(res.d.error || res.d.detail); return; }
      this.ed.id = res.d.id;
      if (opts.isNew) this.ed.againId = res.d.id;      // Převést znovu: beze změny se při zavření zahodí (2.18.0-dev.3)
      this.edApply(res.d);
      this.edFetchChecks();
      this.prepFetch(true);
      this.edFramesLoad();                 // náhledy (2.16.0-dev.7)
    },
    async edOpenJob(job) {
      if (!job || !JOB_EDITABLE_STATES.includes(job.status)) return;
      const force = this.edJobForce === job.id;
      this.edJobForce = 0;
      this.edReset('job', job.id);
      this.pushModalHistory();
      const pre = Promise.all([this.edLoadOpts(), this.presets.loaded ? null : this.presetsLoad()]);
      const res = await this.edPost(`/api/v2/jobs/${job.id}/edit/open`, { force }, 120000);
      await pre;
      if (!this.ed.open) { if (res.ok) this.edPost(`/api/v2/jobs/${job.id}/edit/close`, { token: res.d.token }); return; }
      this.ed.loading = false;
      if (!res.ok) {
        if (res.d.error === 'editing_elsewhere') {
          this.ed.open = false;
          this.edJobForce = job.id;
          clearTimeout(this._edForceTimer);
          this._edForceTimer = setTimeout(() => { this.edJobForce = 0; }, 6000);
          this.toast(this.t('toast_ed_editing_elsewhere'), 'warn');
          return;
        }
        this.ed.error = this.edErrText(res.d.error || res.d.detail);
        return;
      }
      this.edApply(res.d);
      this.ed.token = res.d.token || '';
      clearInterval(this._edKeepTimer);
      this._edKeepTimer = setInterval(() => this.edKeep(), 30000);
      if (res.d.source_ok !== false) this.edFramesLoad();      // náhledy, je-li zdroj v Inputs (2.16.0-dev.7)
      else this.ed.fr.state = 'none';
    },
    async edKeep() {
      if (!this.ed.open || !['job', 'copy'].includes(this.ed.mode) || !this.ed.token) { clearInterval(this._edKeepTimer); return; }
      const res = await this.edPost(`/api/v2/jobs/${this.ed.id}/${this.ed.mode === 'copy' ? 'copy' : 'edit'}/keep`, { token: this.ed.token }, 15000);
      if (!res.ok && res.d.error === 'lock_lost') { this.ed.lockLost = true; clearInterval(this._edKeepTimer); }
    },
    edChanged(kind = '') {
      // změna v editoru: po krátké pauze se úloha pošle Manageru (přepočet rozměrů, stop a příkazu)
      if (!this.ed.task) return;
      this.ed.touched = true;
      if (kind === 'name') this.ed.nameManual = true;
      else if (this.ed.mode === 'draft' && (this.ed.queued || []).length && !this.ed.nameManual) {
        // 2.16.0-dev.17 (N2): další varianta dostane název podle toho, čím se liší od odeslané úlohy (autor 15. 12.)
        const nm = this.edNameAuto();
        if (nm) this.ed.outName = nm;
      }
      this.ed.seq += 1;
      if (kind) this.ed.changed = kind;
      this.ed.confirm = '';
      clearTimeout(this.ed.timer);
      this.ed.timer = setTimeout(() => this.edSend(), kind === 'name' ? 600 : 350);
    },
    edNameBlur() {
      const ed = this.ed;
      if (ed.m && ed.m.out_name && !ed.inflight && ed.seq === this._edSentSeq) ed.outName = ed.m.out_name;      // jinak ho doplní odpověď
    },
    _edUpdateReq(ed) {
      const body = { task: ed.task, out_name: ed.outName, dts_mode: ed.dtsMode, addons: ed.addonsSet || {}, changed: ed.changed };
      let url;
      if (ed.mode === 'job' || ed.mode === 'copy') {
        url = `/api/v2/jobs/${ed.id}/${ed.mode === 'copy' ? 'copy' : 'edit'}/update`;
        Object.assign(body, { token: ed.token, preset_key: ed.presetKey, rebuilt_item: ed.rebuiltItem });
      } else {
        url = `/api/v2/prep/draft/${ed.id}/update`;
      }
      return { url, body };
    },
    async edSend() {
      const ed = this.ed;
      if (!ed.open || !ed.task) return false;
      if (ed.inflight) { ed.pending = true; return false; }
      ed.inflight = true;
      ed.pending = false;
      const seq = ed.seq;
      const sess = ed.sess;
      if (ed.needFork && !(await this.edEnsureFork())) {
        if (ed.sess === sess) ed.inflight = false;
        return false;
      }
      if (ed.sess !== sess) return false;
      const { url, body } = this._edUpdateReq(ed);
      ed.changed = '';
      const p = this.edPost(url, body);
      ed._sendP = p;
      ed._sendSeq = seq;
      const res = await p;
      // mezitím zavřeno a otevřena jiná úloha: odpověď patří starému oknu (nepřepsat nové)
      if (ed.sess !== sess) return res.ok;
      ed.inflight = false;
      if (!ed.open) return res.ok;
      if (!res.ok) {
        if (res.d.error === 'lock_lost') ed.lockLost = true;
        else this.toast(this.edErrText(res.d.error || res.d.detail), 'error');
      } else {
        this._edSentSeq = Math.max(this._edSentSeq || 0, seq);
        this.edApply(res.d, ed.seq !== seq);
        if (ed.mode === 'draft' && res.d.out_name !== undefined) this.edFetchChecks();
      }
      if (ed.pending || ed.seq !== seq) return this.edSend();
      return res.ok;
    },
    async edFlush() {
      // před odesláním / uložením: počkat na rozeslané změny; false = poslední změnu se nepodařilo uložit
      // (2.16.0-dev.15, AUD-5.1: dřív se brala jako uložená a do fronty šla úloha bez ní)
      clearTimeout(this.ed.timer);
      for (let i = 0; i < 60 && this.ed.inflight; i++) await new Promise(r => setTimeout(r, 100));
      if (this.ed.seq !== this._edSentSeq) {
        const ok = await this.edSend();
        for (let i = 0; i < 60 && this.ed.inflight; i++) await new Promise(r => setTimeout(r, 100));
        return Boolean(ok) && this.ed.seq === this._edSentSeq;
      }
      return true;
    },
    edDirtyUnsent() {
      // rozpracovaná úloha s neodeslanou změnou (zavření stránky → dotaz prohlížeče)
      const ed = this.ed;
      return Boolean(ed && ed.open && ed.mode === 'draft' && ed.task && (ed.inflight || ed.seq !== this._edSentSeq));
    },
    async edRebuild(presetKey, title) {
      // jiný preset nebo titul: Manager úlohu sestaví znovu jako HandBrake GUI (stopy podle presetu)
      const ed = this.ed;
      if (!ed.open || ed.busy) return;
      clearTimeout(ed.timer);
      ed.busy = true;
      let res;
      if (ed.mode === 'job' || ed.mode === 'copy') {
        // ručně přepsaný název výstupu se po změně presetu nepřepíše (2.16.0-dev.15, AUD-4.6)
        res = await this.edPost(`/api/v2/jobs/${ed.id}/${ed.mode === 'copy' ? 'copy' : 'edit'}/update`, { token: ed.token, preset_key: presetKey, rebuild: true, out_name: ed.outName });
        if (res.ok) ed.rebuiltItem = res.d.item;
      } else {
        if (ed.needFork && !(await this.edEnsureFork())) { ed.busy = false; return; }
        const body = { rebuild: true };
        if (presetKey != null) body.preset_key = presetKey;
        if (title != null) body.title = Number(title);
        res = await this.edPost(`/api/v2/prep/draft/${ed.id}/update`, body, 180000);
      }
      ed.busy = false;
      if (!ed.open) return;
      if (!res.ok) { this.toast(this.edErrText(res.d.error || res.d.detail), 'error'); return; }
      ed.seq += 1;
      ed.touched = true;
      this._edSentSeq = ed.seq;
      this.edApply(res.d);
      this.edFetchChecks();
      // další varianta (N2): po změně presetu název podle rozdílu proti odeslané úloze
      if (ed.mode === 'draft' && (ed.queued || []).length && !ed.nameManual) this.edChanged('');
    },
    async edEnsureFork() {
      // 2.16.0-dev.17 (N2): první změna po Do fronty – nová rozpracovaná úloha ze stejných hodnot (odeslaná zůstane)
      const ed = this.ed;
      if (!(ed.mode === 'draft' && ed.needFork)) return true;
      const sess = ed.sess;
      const r = await this.edPost(`/api/v2/prep/draft/${ed.id}/fork`, {}, 60000);
      if (ed.sess !== sess || !ed.open) return false;
      if (!r.ok) { this.toast(this.edErrText(r.d.error || r.d.detail), 'error'); return false; }
      ed.id = r.d.id;
      ed.forkOf = r.d.id;
      ed.needFork = false;
      this.edApply(r.d, true);
      this.prepFetch(true);
      return true;
    },
    edNameAuto() {
      // název další varianty: „Název - RF18 NLMeans light“ (nejvýš 3 rozdíly), bez poznatelného rozdílu „Název - v2“
      const ed = this.ed;
      const q = ed.queued || [];
      if (!q.length || !ed.qTask || !ed.task) return '';
      const base = ed.qBase || q[0].stem || '';
      const parts = this.edVariantDiff(ed.qTask, ed.task);
      let nm = parts.length ? base + ' - ' + parts.slice(0, 3).join(' ') : base + ' - v' + (q.length + 1);
      if (q.some(x => x.stem === nm)) nm = nm + ' - v' + (q.length + 1);
      return nm.replace(/[\\/:*?"<>|]+/g, ' ').replace(/\s+/g, ' ').trim();
    },
    edVariantDiff(a, b) {
      // čím se zadání b liší od a – krátké části názvu souboru (kodér, RF, předvolba, filtry, rozlišení, ořez)
      const out = [];
      const sn = o => (o && typeof o === 'object' ? (o.ShortName || o.Key || '') : String(o || ''));
      const cq = t => Number(t.VideoEncodeRateType || 2) === 2;
      if (sn(a.VideoEncoder) !== sn(b.VideoEncoder)) out.push((b.VideoEncoder && b.VideoEncoder.DisplayName) || sn(b.VideoEncoder));
      if (cq(b) && (!cq(a) || Number(a.Quality) !== Number(b.Quality))) out.push('RF' + this.prepRfFmt(b.Quality));
      if (!cq(b) && (cq(a) || Number(a.VideoBitrate) !== Number(b.VideoBitrate))) out.push((Number(b.VideoBitrate) || 0) + 'kbps');
      if (sn(a.VideoPreset) !== sn(b.VideoPreset) && sn(b.VideoPreset)) out.push(sn(b.VideoPreset));
      const flt = (fa, fb, pa, pb, names, extra) => {
        if (Number(fa) === Number(fb) && (!Number(fb) || (sn(pa) === sn(pb) && extra))) return;
        const nb = names[Number(fb)], na = names[Number(fa)];
        out.push(Number(fb) ? nb + (sn(pb) && sn(pb) !== 'default' ? ' ' + sn(pb) : '') : this.t('ed_var_without', na || ''));
      };
      flt(a.DeinterlaceFilter || 0, b.DeinterlaceFilter || 0, a.DeinterlacePreset, b.DeinterlacePreset, { 1: 'Yadif', 2: 'Decomb', 3: 'Bwdif' }, true);
      flt(a.Denoise || 0, b.Denoise || 0, a.DenoisePreset, b.DenoisePreset, { 1: 'HQDN3D', 2: 'NLMeans' }, sn(a.DenoiseTune) === sn(b.DenoiseTune));
      flt(a.Sharpen || 0, b.Sharpen || 0, a.SharpenPreset, b.SharpenPreset, { 1: 'Unsharp', 2: 'LapSharp' }, true);
      const ha = Number(a.MaxHeight || 0), hb = Number(b.MaxHeight || 0);
      if (ha !== hb) out.push(hb ? hb + 'p' : this.t('ed_var_srcres'));
      const ca = Number((a.Cropping || {}).CropMode || 0), cb = Number((b.Cropping || {}).CropMode || 0);
      if (ca !== cb) out.push(this.t('ed_var_crop', this.t('me_crop_' + ({ 0: 'auto', 1: 'loose', 2: 'none', 3: 'custom' }[cb] || 'auto')).toLowerCase()));
      return out;
    },
    edSetPreset(key) {
      if (!key || key === this.ed.presetKey) return;
      this.edRebuild(key === '__rec' ? '' : key, null);                // __rec = zpátky na doporučený i s nastavením (2.20.0-dev.16)
    },
    edSetTitle(n) {
      if (this.ed.mode !== 'draft' || Number(n) === Number(this.ed.m?.title)) return;
      this.edRebuild(null, Number(n));
    },
    async edFetchChecks() {
      if (this.ed.mode !== 'draft' || !this.ed.id) return;
      const r = await this.apiFetch(`/api/v2/prep/draft/${this.ed.id}/checks`, { cache: 'no-store' });
      const d = r.ok ? await r.json().catch(() => ({})) : {};
      if (this.ed.open && Array.isArray(d.checks)) this.ed.checks = d.checks;
    },
    async edQueue(next = false) {
      // Do fronty: chyby zastaví, varování projdou až na druhé kliknutí. „Do fronty a další“ (B7) pak otevře další
      // film ze seznamu ve stavu Připraveno nebo Zkontrolovat (v pořadí tabulky).
      const ed = this.ed;
      if (ed.saving || !ed.m) return;
      if (ed.needFork) {
        // po Do fronty beze změny (N2): nic nového k odeslání – „Do fronty a další“ jen otevře další film
        if (!next) return;
        const srcId0 = ((ed.m || {}).source || {}).id;
        const nx0 = this.prepNextAfter(srcId0, ed.id);
        if (nx0 && nx0.row && nx0.row.id !== srcId0) this.prepDetailBack = null;   // další film jiného zdroje
        this.edClose(true);
        if (nx0) this.edOpenDraft(nx0.row, { draft: nx0.draft });
        else this.toast(this.t('toast_ed_queue_next_none'), 'info');
        return;
      }
      const force = ed.confirm === (next ? 'queue_next' : 'queue');
      ed.saving = true;
      if (!(await this.edFlush())) { ed.saving = false; return; }
      const srcId = ((ed.m || {}).source || {}).id;
      const res = await this.edPost(`/api/v2/prep/draft/${ed.id}/queue`, { force }, 60000);
      ed.saving = false;
      if (res.ok) {
        this.toast(this.t('toast_ed_queued', ed.outName + (ed.m.out_ext || ''), res.d.job_id), 'success');
        if (!next) {
          // 2.16.0-dev.17 (N2): jako HandBrake – okno zůstane otevřené, úloha je ve frontě a další změna připraví
          // další variantu (nová rozpracovaná úloha ze stejných hodnot); Zavřít zvlášť
          ed.queued = [...(ed.queued || []), { id: res.d.job_id, name: ed.outName + (ed.m.out_ext || ''), stem: ed.outName }];
          if (!ed.qTask) { ed.qTask = JSON.parse(JSON.stringify(ed.task || {})); ed.qBase = ed.outName; }
          ed.needFork = true;
          ed.forkOf = 0;
          ed.againId = 0;
          ed.nameManual = false;
          ed.confirm = '';
          this.prepFetch(true);
          this.fetchState?.(true);
          return;
        }
        const nx = this.prepNextAfter(srcId, ed.id);
        if (nx && nx.row && nx.row.id !== srcId) this.prepDetailBack = null;     // další film jiného zdroje (dev.17)
        this.edClose(true);
        this.prepFetch(true);
        this.fetchState?.(true);
        if (nx) this.edOpenDraft(nx.row, { draft: nx.draft });
        else this.toast(this.t('toast_ed_queue_next_none'), 'info');
        return;
      }
      if (res.d.error === 'checks') {
        ed.checks = res.d.checks || [];
        if (!ed.checks.some(c => c.level === 'error')) {
          ed.confirm = next ? 'queue_next' : 'queue';
          clearTimeout(this._edConfirmTimer);
          // potvrzení vyprší u obou tlačítek – dřív jen u „Do fronty“, „Do fronty a další“ zůstalo odjištěné (2.16.0-dev.15)
          this._edConfirmTimer = setTimeout(() => { if (['queue', 'queue_next'].includes(this.ed.confirm)) this.ed.confirm = ''; }, 8000);
        }
        return;
      }
      this.toast(this.edErrText(res.d.error || res.d.detail), 'error');
    },
    async edOpenCopy(h) {
      // Dokončené → Upravit jako novou (2.16.0-dev.7): editor nad kopií hotové / chybové / zrušené úlohy; původní úloha
      // zůstane, „Do fronty“ přidá novou s novým číslem
      if (!h || !['COMPLETED', 'ERROR', 'CANCELLED'].includes(h.status)) return;
      this.edReset('copy', h.id);
      this.pushModalHistory();
      const pre = Promise.all([this.edLoadOpts(), this.presets.loaded ? null : this.presetsLoad()]);
      const res = await this.edPost(`/api/v2/jobs/${h.id}/copy/open`, {}, 120000);
      await pre;
      if (!this.ed.open) { if (res.ok) this.edPost(`/api/v2/jobs/${h.id}/copy/close`, { token: res.d.token }); return; }
      this.ed.loading = false;
      if (!res.ok) { this.ed.error = this.edErrText(res.d.error || res.d.detail); return; }
      this.edApply(res.d);
      this.ed.token = res.d.token || '';
      clearInterval(this._edKeepTimer);
      this._edKeepTimer = setInterval(() => this.edKeep(), 30000);
      if (res.d.source_ok !== false) this.edFramesLoad();
      else this.ed.fr.state = 'none';
    },
    async edQueueCopy() {
      // Do fronty z kopie: chyby zastaví, varování (stejný název, soubor v Outputs) projdou až na druhé kliknutí
      const ed = this.ed;
      if (ed.saving || !ed.m || ed.lockLost) return;
      const force = ed.confirm === 'queue';
      ed.saving = true;
      await this.edFlush();
      const res = await this.edPost(`/api/v2/jobs/${ed.id}/copy/queue`, {
        token: ed.token, task: ed.task, out_name: ed.outName, dts_mode: ed.dtsMode, preset_key: ed.presetKey,
        rebuilt_item: ed.rebuiltItem, force, addons: ed.addonsSet || {}
      }, 60000);
      ed.saving = false;
      if (res.ok) {
        this.toast(this.t('toast_ed_copy_queued', res.d.job_id, ed.id), 'success');
        ed.token = '';
        this.edClose(true);
        this.fetchState?.(true);
        this.prepFetch(true);
        return;
      }
      if (res.d.error === 'lock_lost') { ed.lockLost = true; return; }
      if (res.d.error === 'checks') {
        ed.checks = res.d.checks || [];
        if (!ed.checks.some(c => c.level === 'error')) {
          ed.confirm = 'queue';
          clearTimeout(this._edConfirmTimer);
          this._edConfirmTimer = setTimeout(() => { if (this.ed.confirm === 'queue') this.ed.confirm = ''; }, 8000);
        }
        return;
      }
      this.toast(this.edErrText(res.d.error || res.d.detail), 'error');
    },
    async edSaveJob() {
      const ed = this.ed;
      if (ed.saving || ed.lockLost || !ed.m) return;
      await this.edFlush();
      // varování kontrol (stejný název ve frontě / v Outputs, bez zvuku) projdou až na druhé kliknutí – jako Do fronty
      // (2.16.0-dev.15, GUI-2.1.6: u úpravy čekající úlohy se kontroly dřív vůbec nepočítaly)
      if ((ed.checks || []).some(c => c.level === 'warn') && ed.confirm !== 'save') {
        ed.confirm = 'save';
        clearTimeout(this._edConfirmTimer);
        this._edConfirmTimer = setTimeout(() => { if (this.ed.confirm === 'save') this.ed.confirm = ''; }, 8000);
        return;
      }
      ed.confirm = '';
      ed.saving = true;
      const res = await this.edPost(`/api/v2/jobs/${ed.id}/edit/save`, {
        token: ed.token, task: ed.task, out_name: ed.outName, dts_mode: ed.dtsMode, preset_key: ed.presetKey, rebuilt_item: ed.rebuiltItem,
        addons: ed.addonsSet || {}
      }, 60000);
      ed.saving = false;
      if (res.ok) {
        // zastavená nebo chybná úloha zůstává po uložení zastavená (2.16.0-dev.31)
        const qj = (this.state.queue || []).find(j => j.id === ed.id);
        const stopped = qj && ['CANCELLED', 'ERROR'].includes(qj.status);
        this.toast(this.t(stopped ? 'toast_ed_job_saved_stopped' : 'toast_ed_job_saved', ed.id), 'success');
        ed.token = '';
        this.edClose(true);
        this.fetchState?.(true);
        return;
      }
      if (res.d.error === 'lock_lost') { ed.lockLost = true; return; }
      this.toast(this.edErrText(res.d.error || res.d.detail), 'error');
    },
    edClose(done = false, how = '') {
      const ed = this.ed;
      // 2.16.0-dev.17 (N2): změněná varianta po Do fronty, která se neodeslala – ponechat v Přípravě, nebo zahodit
      // (Nastavení → Příprava: zeptat se / ponechat / zahodit)
      // 2.18.0-dev.3: totéž pro novou úlohu z Převést znovu; beze změny se zahodí bez ptaní
      const loose = ed.mode === 'draft' && ed.id && (ed.id === ed.forkOf || ed.id === ed.againId);
      const again = loose && ed.id === ed.againId;
      if (!done && again && !ed.touched) how = 'discard';
      if (!done && !how && ed.open && loose) {
        const pref = (this.state.settings && this.state.settings.prep_ed_close) || 'ask';
        if (pref === 'ask') {
          ed.closeAsk = true;
          ed.closeNoAsk = false;
          this.pushModalHistory();
          return;
        }
        how = pref;
      }
      ed.closeAsk = false;
      if (how === 'discard' && loose) {
        clearTimeout(ed.timer);
        const did = ed.id, sess = ed.sess, quiet = again && !ed.touched;
        const wait = ed.inflight ? ed._sendP : null;
        (async () => {
          if (wait) await wait.catch(() => null);
          const r = await this.edPost(`/api/v2/prep/draft/${did}/discard`, {}, 30000);
          if (r.ok) { if (!quiet) this.toast(this.t(again ? 'toast_ed_again_discarded' : 'toast_ed_variant_discarded'), 'success'); }
          else if (sess) this.toast(this.edErrText(r.d.error || r.d.detail), 'error');
          this.prepFetch(true);
        })();
        done = true;
      } else if (how === 'keep' && loose) {
        this.toast(this.t(again ? 'toast_ed_again_kept' : 'toast_ed_variant_kept', ed.outName + ((ed.m && ed.m.out_ext) || '')), 'success');
      }
      clearTimeout(ed.timer);
      clearInterval(this._edKeepTimer);
      if ((ed.mode === 'job' || ed.mode === 'copy') && ed.token) this.edPost(`/api/v2/jobs/${ed.id}/${ed.mode === 'copy' ? 'copy' : 'edit'}/close`, { token: ed.token });
      else if (ed.mode === 'draft' && !done && ed.id && !ed.needFork) {
        // zavření během ukládání (2.16.0-dev.15, AUD-5.1): poslední změnu dopsat i po zavření okna
        const unsent = Boolean(ed.task && (ed.inflight || ed.seq !== this._edSentSeq));
        this.edFinishDraft(ed.id, unsent ? {
          req: this._edUpdateReq(ed), seq: ed.seq, wait: ed.inflight ? ed._sendP : null, waitSeq: ed.inflight ? ed._sendSeq : -1
        } : null);
      }
      ed.open = false;
      ed.save.open = false;
      clearTimeout(this._edFrTimer);
      clearTimeout(this._edBigTimer);
      if (ed.mode === 'draft') setTimeout(() => this.prepFetch(true), 400);
      this.prepDetailReturn();
    },
    edCloseAnswer(how) {
      // odpověď v okně „Změněná varianta není ve frontě“; „Příště se neptat“ uloží volbu do Nastavení → Příprava
      if (how === 'back') { this.ed.closeAsk = false; return; }
      if (this.ed.closeNoAsk) this.setPrepSetting('prep_ed_close', how);
      this.edClose(false, how);
    },
    async edFinishDraft(id, last) {
      // zavření editoru rozpracované úlohy: nejdřív odeslat poslední úpravy, pak ji označit jako zkontrolovanou
      // (Zkontrolovat → Připraveno; bez presetu zůstává Zkontrolovat) – 2.16.0-dev.4. Poslední úprava se posílá
      // ze stavu v okamžiku zavření (okno už je zavřené) – až doběhne odesílání předchozí (2.16.0-dev.15, AUD-5.1).
      if (last) {
        let done = false;
        if (last.wait) {
          try { const r = await last.wait; done = Boolean(r && r.ok) && last.waitSeq === last.seq; } catch (e) { done = false; }
        }
        if (!done) {
          const res = await this.edPost(last.req.url, last.req.body);
          if (!res.ok) this.toast(this.edErrText(res.d.error || res.d.detail), 'error');
        }
      }
      await this.edPost(`/api/v2/prep/draft/${id}/reviewed`, {});
      this.prepFetch(true);
    },
    prepNextAfter(srcId, draftId) {
      // další rozpracovaná úloha v pořadí tabulky (po té, která se právě odeslala)
      const flat = [];
      for (const e of this.prepView) for (const r of (e.type === 'series' ? e.rows : [e.row])) {
        for (const j of r.jobs || []) if (['ready', 'review'].includes(j.k)) flat.push({ row: r, draft: j.draft });
      }
      const i = flat.findIndex(x => x.draft === draftId);
      const rest = i >= 0 ? flat.slice(i + 1) : flat.filter(x => x.row.id !== srcId);
      return rest.find(x => x.draft !== draftId) || null;
    },
    async edDiscardDraft() {
      // rozpracovanou úlohu zahodit (dvojí kliknutí)
      if (this.ed.confirm !== 'discard') {
        this.ed.confirm = 'discard';
        clearTimeout(this._edConfirmTimer);
        this._edConfirmTimer = setTimeout(() => { if (this.ed.confirm === 'discard') this.ed.confirm = ''; }, 4000);
        return;
      }
      clearTimeout(this.ed.timer);
      const res = await this.edPost(`/api/v2/prep/draft/${this.ed.id}/delete`, {});
      if (!res.ok) { this.toast(this.edErrText(res.d.error || res.d.detail), 'error'); return; }
      this.ed.open = false;
      this.prepFetch(true);
    },
    async edResetDraft() {
      // Vrátit výchozí (2.16.0-dev.15, R7): úloha znovu z výchozího presetu a pravidel stop, titul zůstane (dvojí kliknutí)
      if (this.ed.confirm !== 'reset') {
        this.ed.confirm = 'reset';
        clearTimeout(this._edConfirmTimer);
        this._edConfirmTimer = setTimeout(() => { if (this.ed.confirm === 'reset') this.ed.confirm = ''; }, 4000);
        return;
      }
      clearTimeout(this.ed.timer);
      const res = await this.edPost(`/api/v2/prep/draft/${this.ed.id}/reset`, {});
      if (!res.ok) { this.toast(this.edErrText(res.d.error || res.d.detail), 'error'); return; }
      this.ed.open = false;
      this.toast(this.t('toast_ed_reset'), 'info');
      this.prepFetch(true);
    },
    // ---------------------------------------------------------------- náhledy (2.16.0-dev.7)
    framesSvcText(sv) {
      // kdo náhled připravuje: worker / Manager / čeká na volný worker
      const s = sv || {};
      if (s.state === 'worker' && s.worker) return this.t('frames_by_worker', s.worker);
      if (s.state === 'local') return this.t('frames_by_manager');
      return this.t('frames_wait_worker');
    },
    // Změřit velikost všech vybraných úloh na ukázkách filmu, nebo měření zastavit (2.20.0-dev.19); postup je v řádcích a nahoře v souhrnu
    async prepSizeBulk() {
      const stop = this.prepSelSizing;
      const r = await this.apiFetch('/api/v2/prep/size/bulk', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ draft_ids: this.prepSelJobIds, stop }) }, 120000);
      const d = r.ok ? await r.json().catch(() => ({})) : {};
      if (!d.ok) this.toast(this.framesErrText(d.err), 'error');
      else if (!stop) this.toast(d.n ? this.t('toast_prep_size', d.n) : this.t('toast_prep_size_none'), d.n ? 'success' : 'info');
      await this.prepFetch(true);
      this.prepSchedule();
    },
    framesErrText(code) {
      const k = 'frames_err_' + String(code || 'failed');
      const s = this.t(k);
      return s === k ? this.t('frames_err_failed') : s;
    },
    prepTlThumbToggle(tt) {
      const d = this.prepDetail;
      const on = !d.exp[tt.key];
      d.exp = { ...d.exp, [tt.key]: on };
      if (on && !(d.thumbs[tt.key] && d.thumbs[tt.key].state === 'ready')) this.prepTlThumbsLoad(tt.key);
    },
    async prepTlThumbsLoad(key, retry = false) {
      const d = this.prepDetail;
      const sid = d.id;
      this._prepThumbTimers = this._prepThumbTimers || {};
      clearTimeout(this._prepThumbTimers[key]);
      const r = await this.apiFetch('/api/v2/prep/frames', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sid, key, retry }) }, 30000).catch(() => null);
      if (!d.open || d.id !== sid || !d.exp[key]) return;
      const res = r && r.ok ? await r.json().catch(() => ({})) : { state: 'error', err: 'failed' };
      d.thumbs = { ...d.thumbs, [key]: res };
      this._prepThumbTry = this._prepThumbTry || {};
      if (res.state !== 'pending') this._prepThumbTry[key] = 0;
      else this._prepThumbTimers[key] = setTimeout(() => this.prepTlThumbsLoad(key), this.framesWait(this._prepThumbTry[key] = (this._prepThumbTry[key] || 0) + 1));
    },
    // čekání před dalším dotazem na připravovaný snímek (2.16.0-dev.18, P20): 0,35 / 0,5 / 0,8 s, pak 1,5 s
    framesWait(n) { return [350, 500, 800][n - 1] || 1500; },
    edFramesReq() {
      const ed = this.ed;
      return ed.mode === 'draft' ? { draft: ed.id } : { job: ed.id };        // úloha ve frontě i kopie hotové úlohy
    },
    async edFramesLoad(retry = false) {
      const ed = this.ed;
      if (!ed.open || !ed.id) return;
      clearTimeout(this._edFrTimer);
      const seq = (this._edFrSeq = (this._edFrSeq || 0) + 1);
      const id = ed.id;
      if (ed.fr.state !== 'ready' || retry) ed.fr.state = 'pending';
      const r = await this.apiFetch('/api/v2/prep/frames', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...this.edFramesReq(), retry }) }, 30000).catch(() => null);
      if (!ed.open || ed.id !== id || seq !== this._edFrSeq) return;
      const res = r && r.ok ? await r.json().catch(() => ({})) : { state: 'error', err: 'failed' };
      const fr = ed.fr;
      if (res.key && res.key !== fr.key) { fr.big = null; }
      fr.state = res.state || 'error';
      fr.key = res.key || '';
      fr.svc = res.svc || null;
      fr.err = res.err || '';
      if (res.state === 'ready') {
        fr.frames = res.frames || [];
        if (fr.i >= fr.frames.length) fr.i = 0;
        this._edFrTry = 0;
        this.edFrameBigLoad();          // 2.16.0-dev.17 (N4): Po převodu je výchozí – snímek se připraví hned
      } else if (res.state === 'pending') {
        this._edFrTimer = setTimeout(() => this.edFramesLoad(), this.framesWait(this._edFrTry = (this._edFrTry || 0) + 1));
      }
    },
    edFrameGo(i, auto = false) {
      // 2.16.0-dev.17 (N4): starý snímek zůstane vidět, dokud se nenačte nový (žádné probliknutí); připravený
      // snímek z mezipaměti se ukáže hned
      const fr = this.ed.fr;
      const n = (fr.frames || []).length;
      if (!n) return;
      if (!auto) fr.tryAll = -1;
      this.edPanKeep();
      fr.i = (Number(i) + n) % n;
      const hit = this.edBigHit();
      fr.tryErr = '';
      if (hit) { fr.big = hit; fr.bigBusy = false; this.edPanApply(); this.edFramePrefetch(); this.edFrameAltLoad(); this.edTryLoad(); return; }
      this.edFrameBigLoad();
    },
    edFrameSet(mode, zoom) {
      const fr = this.ed.fr;
      const before = this.edBigView();
      this.edPanKeep();
      if (mode) fr.mode = mode;
      if (zoom && zoom !== fr.zoom) this._edPanAt = null;            // 100 % začíná uprostřed obrazu
      if (zoom) fr.zoom = zoom;
      // přizpůsobit oknu: velký snímek je vždy Po převodu (Původní = snímek editoru), takže přepnutí nic nenačítá
      if (this.edBigView() === before && fr.big && fr.big.i === fr.i) { this.edPanApply(); this.edFrameAltLoad(); return; }
      const hit = this.edBigHit();
      if (hit) { fr.big = hit; this.edPanApply(); this.edFrameAltLoad(); this.edTryLoad(); return; }
      this.edFrameBigLoad();
    },
    // který velký snímek je potřeba: 100 % = zvolený pohled, přizpůsobit oknu = vždy Po převodu (2.16.0-dev.17, N4)
    edBigView() { const fr = this.ed.fr; return fr.zoom === '100' ? (fr.mode === 'result' ? 'result' : 'source') : 'result'; },
    edBigKey(i, view) { return this.ed.id + '|' + i + '|' + view + '|' + (view === 'result' ? this.edGeoSig : view === 'enc' ? this.edTrySig : ''); },
    // velký snímek z mezipaměti; se zapnutým skutečným převodem má přednost převedený
    edBigHit(view = this.edBigView()) {
      const c = this._edBigCache, i = this.ed.fr.i;
      return c && ((this.ed.fr.real && view === 'result' && c.get(this.edBigKey(i, 'enc'))) || c.get(this.edBigKey(i, view)));
    },
    edFrBadge() { const b = this.ed.fr.big; return this.t(b && b.view === 'enc' ? 'ed_try' : 'ed_frames_result'); },
    // ---- Skutečný převod místo složeného pohledu Po převodu (2.20.0-dev.10): worker převede pár vteřin kolem snímku se současným nastavením.
    // Do té doby zůstane vidět složený snímek; po změně nastavení nebo snímku se převádí znovu (Manager předchozí převod zastaví).
    edTryToggle() {
      const fr = this.ed.fr;
      fr.real = !fr.real;
      fr.tryAll = -1;
      fr.tryErr = '';
      if (fr.real) { fr.mode = 'result'; if (this.edBigReady) this.edTryLoad(true); else this.edFrameBigLoad(); return; }
      clearTimeout(this._edTryTimer);
      this._edTrySeq = (this._edTrySeq || 0) + 1;
      fr.tryBusy = null;
      if (this.edBigView() !== 'result') return;
      const hit = this.edBigHit();
      if (hit) { fr.big = hit; this.edPanApply(); } else this.edFrameBigLoad();
    },
    // Všechna místa za sebou (tryAll = kde se začínalo, -1 = ne): průměr z nich odhadne velikost celého filmu mnohem líp než jedno místo.
    edTryLeft() { const fr = this.ed.fr, v = fr.tries.sig === this.edTrySig ? fr.tries.v : {}; return (fr.frames || []).map((f, i) => i).filter(i => fr.frames[i].url && !v[i]); },
    edTryAll() {
      const fr = this.ed.fr;
      if (fr.tryAll >= 0) { fr.tryAll = -1; return; }
      fr.tryAll = fr.i;
      this.edTryNext();
    },
    edTryNext() {
      const fr = this.ed.fr, left = this.edTryLeft(), at = fr.tryAll;
      if (at < 0) return;
      if (!left.length || fr.tryErr) fr.tryAll = -1;
      this.edFrameGo(left.length && !fr.tryErr ? left.find(i => i >= fr.i) ?? left[0] : at, true);
    },
    edTryShow(big) {
      const fr = this.ed.fr, sig = this.edTrySig;
      if (fr.tries.sig !== sig) fr.tries = { sig, v: {} };
      fr.tries.v[big.i] = big.kbps || 1;
      if (fr.tryAll >= 0 && fr.i === big.i) this.$nextTick(() => this.edTryNext());
      if (fr.i !== big.i || !fr.real || this.edBigView() !== 'result') return;
      this.edPanKeep();
      fr.big = big;
      this.edPanApply();
    },
    async edTryLoad(retry = false) {
      const ed = this.ed, fr = ed.fr;
      clearTimeout(this._edTryTimer);
      if (!ed.open || fr.state !== 'ready' || !fr.real) return;
      const seq = (this._edTrySeq = (this._edTrySeq || 0) + 1), i = fr.i, id = ed.id, key = this.edBigKey(i, 'enc');
      const hit = this._edBigCache && this._edBigCache.get(key);
      if (hit) { fr.tryBusy = null; this.edTryShow(hit); return; }
      if (!fr.tryBusy) fr.tryBusy = {};
      const r = await this.apiFetch('/api/v2/prep/frames/view', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...this.edFramesReq(), i, view: 'enc', task: ed.task, retry }) }, 60000).catch(() => null);
      const res = r && r.ok ? await r.json().catch(() => ({})) : { state: 'error', err: 'try_failed' };
      if (!ed.open || ed.id !== id || seq !== this._edTrySeq) return;
      if (res.state === 'pending') {
        fr.tryBusy = { svc: res.svc || null, frac: res.frac || 0 };
        this._edTryTimer = setTimeout(() => this.edTryLoad(), 900);
        return;
      }
      if (res.state !== 'ready' || !res.url) { fr.tryBusy = null; fr.tryAll = -1; fr.tryErr = this.framesErrText(res.err || 'try_failed'); return; }
      const img = new Image();
      img.src = res.url;
      await img.decode().catch(() => null);
      if (!ed.open || ed.id !== id || seq !== this._edTrySeq) return;
      const big = { ...res, view: 'enc', i };
      this._edBigCache = this._edBigCache || new Map();
      this._edBigCache.set(key, big);
      fr.tryBusy = null;
      this.edTryShow(big);
    },
    edTryBusyText() {
      const b = this.ed.fr.tryBusy || {}, s = b.svc || {};
      return s.state === 'worker' && s.worker ? this.t('ed_try_busy', s.worker, Math.round((b.frac || 0) * 100)) : this.t('ed_try_queue');
    },
    // Velikost souboru podle ukázek (2.20.0-dev.16, komponenta hb-size): měří worker na pozadí, okno se jen ptá, jak je daleko. Nastavení, které
    // je v editoru, se začne měřit samo.
    async sizeOpen() {
      Object.assign(this.sizeW, { open: true, d: null, err: '', busy: false, add: { pk: '', rf: '', pre: '' } });
      await this.sizeAct();
      const d = this.sizeW.d;
      if (this.sizeW.open && d && d.can && d.cq && !d.rows.some(r => r.cur)) this.sizeAct('run');
    },
    sizeClose() { clearTimeout(this._szTimer); this.sizeW.open = false; },
    async sizeAct(act = 'state', more = {}) {
      const s = this.sizeW, seq = (this._szSeq = (this._szSeq || 0) + 1), ed = this.ed;
      clearTimeout(this._szTimer);
      if (act !== 'state') s.busy = true;
      const r = await this.apiFetch('/api/v2/prep/size', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...this.edFramesReq(), task: ed.task, act, ...more }) }, 60000).catch(() => null);
      const d = r && r.ok ? await r.json().catch(() => ({})) : {};
      if (act !== 'state') s.busy = false;
      if (!s.open || !ed.open || seq !== this._szSeq) return;
      s.err = d.ok ? '' : this.framesErrText(d.err || 'try_failed');
      if (d.ok) {
        s.d = d;
        const c = d.rows.find(x => x.cur && x.b);
        if (c && ed.m) ed.m.est = { b: c.b, lo: c.lo, hi: c.hi, src: d.src, m: c.n };                 // odhad na kartě Video hned ze změřeného
      }
      if (!d.ok || d.busy) this._szTimer = setTimeout(() => this.sizeAct(), d.ok ? 1500 : 5000);
    },
    // převzít nastavení řádku: jiný preset se v editoru přepne i se zvukem, potom obraz přesně podle řádku
    async sizeUse(x) {
      const ed = this.ed;
      if (x.l.pk && x.l.pk !== ed.presetKey) await this.edRebuild(x.l.pk, null);
      if (!ed.open || !ed.task || (x.l.pk && x.l.pk !== ed.presetKey)) return;
      Object.assign(ed.task, JSON.parse(JSON.stringify(x.t)));
      this.edChanged('');
      this.sizeAct();
    },
    // Ukázka se zvukem (2.20.0-dev.12): 25 s filmu do přehrávače (komponenta hb-sample) – z editoru s vybranou stopou nebo titulky, nebo titul disku
    edSample(o = {}) {
      const at = this.edAudioMenu(), first = ((this.ed.task.AudioTracks || [])[0] || {}).ScannedTrack;
      const audio = o.audio || Number((first || {}).TrackNumber) || (at[0] || {}).tn || 0;
      if (audio && !at.some(x => x.tn === audio)) at.push({ tn: audio, label: this.edAudioSrcLabel((this.edSti.AudioTracks || []).find(x => Number(x.TrackNumber) === audio) || { TrackNumber: audio }) });
      this.sampleOpen({ q: this.edFramesReq(), name: String(this.ed.task.Destination || '').split(/[\\/]/).pop(), n: 10, i: this.ed.fr.i || 0, audio, sub: o.sub || 0, at, geo: this.edGeo,
        st: this.edSubSources.filter(x => !x.IsFakeForeignAudioScanTrack).map(x => ({ tn: Number(x.TrackNumber), label: this.edSubSrcLabel(x) })) });
    },
    sampleOpen(o) {
      if (this.ed.open && this.ed.fr.full) this.edFullClose();
      Object.assign(this.sample, { open: true, audio: 0, sub: 0, at: [], st: [], geo: null, url: '', pos: null, svc: null, frac: 0, err: '' }, o);
      this.sampleLoad();
    },
    sampleClose() { clearTimeout(this._smpTimer); this.sample.open = false; },
    sampleSet(o) {
      const s = this.sample;
      Object.assign(s, o, { url: '', svc: null, frac: 0, err: '' }, 'i' in o ? { pos: null } : {});
      s.i = (s.i + s.n) % s.n;
      this.sampleLoad();
    },
    async sampleLoad(retry = false) {
      const s = this.sample, seq = (this._smpSeq = (this._smpSeq || 0) + 1);
      clearTimeout(this._smpTimer);
      s.err = '';
      const r = await this.apiFetch('/api/v2/prep/sample', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...s.q, i: s.i, audio: s.audio, sub: s.sub, geo: s.geo, retry }) }, 60000).catch(() => null);
      if (!s.open || seq !== this._smpSeq) return;
      const res = r && r.ok ? await r.json().catch(() => ({})) : {};
      if (!s.open || seq !== this._smpSeq) return;
      if (res.state === 'pending') {
        Object.assign(s, { svc: res.svc || null, frac: res.frac || 0 });
        this._smpTimer = setTimeout(() => this.sampleLoad(), 900);
      } else if (res.state === 'ready' && res.url) Object.assign(s, { url: res.url, pos: res.pos });
      else s.err = this.framesErrText(res.err || 'clip_failed');
    },
    sampleText() {
      const s = this.sample, v = s.svc || {};
      return v.state === 'worker' && v.worker ? this.t('smp_busy', v.worker, Math.round((s.frac || 0) * 100)) : this.t(v.state === 'local' ? 'smp_local' : 'ed_try_queue');
    },
    async edFramePrefetch() {
      // připravit dopředu: Po převodu pro sousední snímky (další, předchozí) – po jednom, ať Manager nezahltí
      const ed = this.ed, fr = ed.fr;
      if (!ed.open || fr.state !== 'ready' || this.edBigView() !== 'result') return;
      const n = (fr.frames || []).length;
      if (n < 2) return;
      this._edBigCache = this._edBigCache || new Map();
      const id = ed.id;
      for (const d of [1, -1, 2]) {
        const i = (fr.i + d + n) % n, key = this.edBigKey(i, 'result');
        if (this._edBigCache.has(key)) continue;
        const r = await this.apiFetch('/api/v2/prep/frames/view', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...this.edFramesReq(), i, view: 'result', geo: this.edGeo }) }, 60000).catch(() => null);
        if (!ed.open || ed.id !== id) return;
        const res = r && r.ok ? await r.json().catch(() => ({})) : null;
        if (!res || res.state !== 'ready' || !res.url) return;          // čeká na servisní úlohu – nechat na později
        const img = new Image();
        img.src = res.url;                                             // prohlížeč si obrázek stáhne předem
        this._edBigCache.set(key, { ...res, view: 'result', i });
      }
    },
    async edFrameBigLoad() {
      // Původní ve skutečném rozlišení / Po převodu podle úlohy: snímek zdroje v plném rozlišení připraví servisní úloha,
      // pohled složí Manager (2.16.0-dev.7)
      const ed = this.ed;
      const fr = ed.fr;
      if (!ed.open || fr.state !== 'ready') return;
      clearTimeout(this._edBigTimer);
      const seq = (this._edBigSeq = (this._edBigSeq || 0) + 1);
      const id = ed.id, i = fr.i, view = this.edBigView();
      if (fr.big && fr.big.view === view) this.edPanKeep();                // změna ořezu nebo rozměru
      fr.bigBusy = true;
      const r = await this.apiFetch('/api/v2/prep/frames/view', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...this.edFramesReq(), i, view, geo: view === 'result' ? this.edGeo : null }) }, 60000).catch(() => null);
      if (!ed.open || ed.id !== id || seq !== this._edBigSeq) return;
      const res = r && r.ok ? await r.json().catch(() => ({})) : { state: 'error', err: 'failed' };
      if (res.state === 'pending') {
        fr.big = { state: 'pending', svc: res.svc || null, view };
        this._edBigTimer = setTimeout(() => this.edFrameBigLoad(), this.framesWait(this._edBigTry = (this._edBigTry || 0) + 1));
        return;
      }
      this._edBigTry = 0;
      if (res.state === 'ready' && res.url) {
        // 2.16.0-dev.18 (P20): přepnout, až když prohlížeč obrázek opravdu má – do té doby zůstane vidět snímek zdroje
        const img = new Image();
        img.src = res.url;
        await img.decode().catch(() => null);
        if (!ed.open || ed.id !== id || seq !== this._edBigSeq) return;
      }
      fr.bigBusy = false;
      fr.big = { ...res, view, i };
      if (res.state === 'ready') {
        this._edBigCache = this._edBigCache || new Map();
        this._edBigCache.set(this.edBigKey(i, view), fr.big);
        this.edPanApply();
        this.edFramePrefetch();
        this.edFrameAltLoad();
        if (view === 'result') this.edTryLoad();
      }
    },
    // 2.16.0-dev.17 (N4): náhled výchozí Po převodu; podržení = Původní jen po dobu stisku, krátké kliknutí přepne
    edFrameDown(ev) {
      if (ev && ev.button !== undefined && ev.button !== 0) return;
      this._edFrDownAt = Date.now();
      this.ed.fr.hold = true;
    },
    edFrameUp() {
      if (!this.ed.fr.hold) return;
      const quick = Date.now() - (this._edFrDownAt || 0) < 280;
      this.ed.fr.hold = false;
      if (quick) this.edFrameSet(this.ed.fr.mode === 'result' ? 'source' : 'result');
    },
    edFrameLeave() { this.ed.fr.hold = false; },
    // 100 % (2.17.0-dev.7): tažení myší posouvá obraz v rámečku, krátké kliknutí přepne Po převodu / Původní, podržení bez
    // pohybu ukáže druhý pohled jen po dobu stisku. Na dotyku posouvá prst (prohlížeč sám), klepnutí přepne.
    edFrame100() {
      const fr = this.ed.fr, a = fr.alt;
      return fr.hold && fr.big && a && a.i === fr.i && a.view !== fr.big.view && a.key === this.edBigKey(fr.i, a.view) ? a : fr.big;
    },
    edPanDown(ev) {
      if (ev.button !== undefined && ev.button !== 0) return;
      const box = ev.currentTarget.closest('[data-ed-fr-view]');
      if (!box) return;
      clearTimeout(this._edPanTimer);
      const p = this._edPan = { box, x: ev.clientX, y: ev.clientY, l: box.scrollLeft, t: box.scrollTop, at: Date.now(), moved: false, touch: ev.pointerType === 'touch' };
      if (!p.touch) { try { ev.currentTarget.setPointerCapture(ev.pointerId); } catch (e) { /* nic */ } }
      this._edPanTimer = setTimeout(() => { if (this._edPan === p && !p.moved) { this.edPanSave(box); this.ed.fr.hold = true; this.edPanApply(); } }, 280);
    },
    edPanMove(ev) {
      const p = this._edPan;
      if (!p) return;
      const dx = ev.clientX - p.x, dy = ev.clientY - p.y;
      if (!p.moved && Math.abs(dx) + Math.abs(dy) < 5) return;
      if (!p.moved) {
        p.moved = true;
        clearTimeout(this._edPanTimer);
        if (this.ed.fr.hold) { p.l = p.box.scrollLeft; p.t = p.box.scrollTop; p.x = ev.clientX; p.y = ev.clientY; }
        this.ed.fr.drag = !p.touch;
        return;
      }
      if (p.touch) return;
      p.box.scrollLeft = p.l - dx;
      p.box.scrollTop = p.t - dy;
    },
    edPanUp(cancel) {
      const p = this._edPan, fr = this.ed.fr;
      clearTimeout(this._edPanTimer);
      this._edPan = null;
      fr.drag = false;
      if (!p) return;
      const held = fr.hold;
      this.edPanSave(p.box);
      fr.hold = false;
      if (!cancel && !p.moved && !held) this.edFrameSet(fr.mode === 'result' ? 'source' : 'result');
      else if (held) this.edPanApply();
    },
    // Místo filmu uprostřed rámečku (0–1 v obraze po ořezu), aby přepnutí pohledu i snímku zůstalo na stejném místě
    edPanCrop(big) {
      const c = big && big.view === 'source' ? this.edCropBox : null;
      return c ? { l: c.l / 100, t: c.t / 100, w: Math.max(0.05, 1 - (c.l + c.r) / 100), h: Math.max(0.05, 1 - (c.t + c.b) / 100) } : { l: 0, t: 0, w: 1, h: 1 };
    },
    edPanSave(box) {
      if (this.ed.fr.zoom !== '100' || !box || !box.scrollWidth) return;
      const c = this.edPanCrop(this.edFrame100());
      this._edPanAt = { x: ((box.scrollLeft + box.clientWidth / 2) / box.scrollWidth - c.l) / c.w, y: ((box.scrollTop + box.clientHeight / 2) / box.scrollHeight - c.t) / c.h };
    },
    // Kolečko, posuvník nebo prst posouvá prohlížeč sám – místo si zapamatovat, než se snímek nebo pohled vymění
    edPanKeep() {
      const fr = this.ed.fr;
      if (fr.zoom === '100' && fr.big && fr.big.state === 'ready' && !fr.hold) this.edPanSave(this.edFrView());
    },
    // Rámeček, ve kterém se obraz posouvá: přes celou obrazovku, jinak v záložce Rozměry
    edFrView() {
      const el = this.ed.fr.full ? document.querySelector('[data-ed-full]') : this.edFramesEl;
      return el && el.querySelector('[data-ed-fr-view]');
    },
    // Náhled přes celou obrazovku (2.19.0-dev.4): vrstva hb-ed-full přes celé okno a k tomu režim celé obrazovky, kde ho prohlížeč
    // umí (iPhone ne). Když ho uživatel ukončí sám (Esc, gesto), zavře se i náhled (edFullChange).
    edFullOpen() {
      this.edPanKeep();
      this.ed.fr.full = true;
      this.$nextTick(() => {
        const el = document.querySelector('[data-ed-full]');
        if (!el) return;
        el.focus();
        try { const p = el.requestFullscreen && el.requestFullscreen(); if (p && p.catch) p.catch(() => {}); } catch (e) { /* zůstane přes celé okno */ }
        this.edPanApply();
      });
    },
    edFullClose() {
      if (!this.ed.fr.full) return;
      this.edPanKeep();
      this.ed.fr.full = false;
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      this.edPanApply();
    },
    edFullChange() {
      if (document.fullscreenElement) this.edPanApply();                   // obrazovka je teď větší
      else this.edFullClose();
    },
    edFullKey(ev) {
      const k = ev.key, act = { Escape: () => this.edFullClose(), ArrowLeft: () => this.edFrameGo(this.ed.fr.i - 1), ArrowRight: () => this.edFrameGo(this.ed.fr.i + 1),
        ' ': () => this.edFrameSet(this.ed.fr.mode === 'result' ? 'source' : 'result') }[k];
      if (act) { ev.preventDefault(); act(); }
    },
    edPanApply() {
      this.$nextTick(() => {
        const box = this.edFrView();
        if (!box || this.ed.fr.zoom !== '100') return;
        const c = this.edPanCrop(this.edFrame100()), at = this._edPanAt || { x: 0.5, y: 0.5 };
        box.scrollLeft = Math.max(0, (c.l + at.x * c.w) * box.scrollWidth - box.clientWidth / 2);
        box.scrollTop = Math.max(0, (c.t + at.y * c.h) * box.scrollHeight - box.clientHeight / 2);
      });
    },
    async edFrameAltLoad() {
      // 100 %: druhý pohled téhož snímku předem, ať ho podržení ukáže hned
      const ed = this.ed, fr = ed.fr;
      if (!ed.open || fr.state !== 'ready' || fr.zoom !== '100') return;
      const view = this.edBigView() === 'result' ? 'source' : 'result', i = fr.i, id = ed.id, key = this.edBigKey(i, view);
      const hit = this.edBigHit(view);
      if (hit) { fr.alt = { ...hit, key: this.edBigKey(i, hit.view) }; return; }
      if (this._edAltKey === key) return;                 // už se připravuje
      this._edAltKey = key;
      const r = await this.apiFetch('/api/v2/prep/frames/view', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...this.edFramesReq(), i, view, geo: view === 'result' ? this.edGeo : null }) }, 60000).catch(() => null);
      this._edAltKey = '';
      const res = r && r.ok ? await r.json().catch(() => ({})) : null;
      if (!ed.open || ed.id !== id || !res || res.state !== 'ready' || !res.url) return;
      const img = new Image();
      img.src = res.url;
      await img.decode().catch(() => null);
      this._edBigCache = this._edBigCache || new Map();
      this._edBigCache.set(key, { ...res, view, i });
      if (ed.id === id && fr.i === i) fr.alt = { ...res, view, i, key };
    },
    // 2.16.0-dev.17 (N2): další varianta z otevřeného editoru – stejný název jako už odeslaná úloha → návrh „ - v2“
    edNameTaken() { return !this.ed.needFork && (this.ed.queued || []).some(q => q.name === this.ed.outName + ((this.ed.m && this.ed.m.out_ext) || '')); },
    edNameNext() { return this.edNameAuto() || (String(this.ed.outName || '') + ' - v' + ((this.ed.queued || []).length + 1)); },
    edUseNameNext() { this.ed.nameManual = false; this.edChanged(''); },
    edFrameShown() { return this.ed.fr.hold ? (this.ed.fr.mode === 'result' ? 'source' : 'result') : this.ed.fr.mode; },
    edFrameImgStyle(big) {
      // 100 %: jeden bod snímku = jeden bod obrazovky (i na displeji s větším měřítkem)
      if (!big || !big.w || this.ed.fr.zoom !== '100') return {};
      const dpr = window.devicePixelRatio || 1;
      return { width: (big.w / dpr) + 'px', maxWidth: 'none', height: big.h ? (big.h / dpr) + 'px' : 'auto' };
    },
    // Výška náhledu v Rozměrech (2.16.0-dev.7): na širokém okně je náhled vlevo „přilepený“ nahoře a má se vejít celý
    // i s pásem snímků. Viditelná výška těla editoru se mění s patičkou (kontroly, varování), zbytek karty náhledu s textem
    // a pásem snímků – obojí se měří (ResizeObserver) a výsledek jde do CSS proměnné --ed-frame-max (index.html, .hb-fr-max).
    edBodyRef(el) {
      if (el && this.edBodyEl === el) return;
      if (this.edBodyObs) { try { this.edBodyObs.disconnect(); } catch (e) { /* nic */ } }
      this.edBodyObs = null;
      this.edBodyEl = el || null;
      this.edFramesEl = null;
      if (!el || typeof ResizeObserver === 'undefined') return;
      this.edBodyObs = new ResizeObserver(() => this.edFrameFitSoon());
      this.edBodyObs.observe(el);
    },
    edFramesRef(el) {
      if (el && this.edFramesEl === el) return;
      if (this.edFramesEl && this.edBodyObs) { try { this.edBodyObs.unobserve(this.edFramesEl); } catch (e) { /* nic */ } }
      this.edFramesEl = el || null;
      if (el && this.edBodyObs) this.edBodyObs.observe(el);
    },
    edFrameFitSoon() {
      // změna velikosti až v dalším snímku obrazovky – ne přímo v ResizeObserveru (jinak hlášení o smyčce)
      if (this.edFitRaf) return;
      this.edFitRaf = requestAnimationFrame(() => { this.edFitRaf = 0; this.edFrameFit(); });
    },
    edFrameFit() {
      const body = this.edBodyEl, card = this.edFramesEl;
      if (!body || !card || !body.isConnected || !card.isConnected) return;
      const view = card.querySelector('[data-ed-fr-view]');
      if (!view) return;
      const cs = getComputedStyle(body);
      const avail = body.clientHeight - (parseFloat(cs.paddingTop) || 0) - (parseFloat(cs.paddingBottom) || 0);
      const rest = card.getBoundingClientRect().height - view.getBoundingClientRect().height;
      if (!(avail > 0) || !(rest >= 0)) return;
      const v = Math.max(192, Math.floor(avail - rest - 6)) + 'px';
      if (body.style.getPropertyValue('--ed-frame-max') !== v) body.style.setProperty('--ed-frame-max', v);
    },
    edFrameTime(f) { return f && f.pos != null ? this.prepFmtDur(f.pos) : ''; },
    async framesUsageLoad() {
      const r = await this.apiFetch('/api/v2/prep/frames/usage', { cache: 'no-store' }, 15000).catch(() => null);
      if (r && r.ok) this.framesUsage = await r.json().catch(() => null);
    },
    async framesClear() {
      // Vymazat náhledy (dvě kliknutí) – jen mezipaměť náhledů
      if (!this.framesClearConfirm) {
        this.framesClearConfirm = true;
        clearTimeout(this._framesClearTimer);
        this._framesClearTimer = setTimeout(() => { this.framesClearConfirm = false; }, 4000);
        return;
      }
      this.framesClearConfirm = false;
      const r = await this.apiFetch('/api/v2/prep/frames/clear', { method: 'POST' }, 60000).catch(() => null);
      if (r && r.ok) {
        this.framesUsage = await r.json().catch(() => null);
        this.toast(this.t('toast_frames_cleared'), 'success');
      } else this.toast(this.t('frames_err_failed'), 'error');
    },
    framesSizeText(u) {
      if (!u) return '';
      return this.t('set_frames_usage', this.prepFmtSize(u.bytes) || '0 MB', u.count || 0, u.limit_mb || 0);
    },
    setFramesCacheMb(v) {
      const n = Math.min(20000, Math.max(100, Math.round(Number(v) || 500)));
      this.setPrepSetting('prep_frames_cache_mb', n);
      if (this.framesUsage) this.framesUsage = { ...this.framesUsage, limit_mb: n };
      clearTimeout(this._framesUsageTimer);
      this._framesUsageTimer = setTimeout(() => this.framesUsageLoad(), 2500);   // úklid na nový limit doběhne na pozadí
    },
    edErrText(code) {
      const c = String(code || 'failed');
      const k = 'ed_err_' + c;
      const s = this.t(k);
      return s === k ? this.t('ed_err_failed') : s;
    },
    edCheckText(c) {
      if (!c) return '';
      if (c.code === 'name_in_queue') return this.t('ed_chk_name_in_queue', c.job_id || '?');
      if (c.code === 'hb_version') return this.t('ed_chk_hb_version', c.scan || '?', c.cluster || '?');
      if (c.code === 'hb112') {
        const w = c.workers || [];
        return w.length ? this.t('ed_chk_hb112', this.hbNeedText(c.need), w.join(', ')) : this.t('ed_chk_hb112_none', this.hbNeedText(c.need));
      }
      if (c.code === 'crop_diff') return this.t('ed_chk_crop_' + (c.side || 'tb'), c.a || 0, c.b || 0);
      const k = 'ed_chk_' + c.code;
      const s = this.t(k);
      return s === k ? c.code : s;
    },
    // --- titul, rozsah
    edTitleLabel(tt) {
      const parts = [this.t('ed_title_no', tt.title)];
      if (tt.playlist) parts.push(tt.playlist);
      if (tt.duration) parts.push(this.prepFmtDur(tt.duration));
      if (tt.chapters) parts.push(this.t('ed_title_chapters', tt.chapters));
      if (tt.main) parts.push('★');
      return parts.join(' · ');
    },
    edRangeMax() {
      const t = this.ed.task || {};
      if (Number(t.PointToPointMode) === 0) return Math.max(1, (this.edSti.Chapters || []).length);
      return 0;
    },
    edSetRangeMode(v) {
      const t = this.ed.task;
      const mode = Number(v);
      t.PointToPointMode = mode;
      const dur = Math.max(1, Math.round(this.edDurationS || 0));
      if (mode === 0) { t.StartPoint = 1; t.EndPoint = Math.max(1, (this.edSti.Chapters || []).length); }
      else if (mode === 1) { t.StartPoint = 0; t.EndPoint = dur; }
      else { const fps = Number(this.edSti.Fps || 25); t.StartPoint = 0; t.EndPoint = Math.round(dur * fps); }
      this.edChanged('');
    },
    // --- rozměry
    edResLimit() {
      const t = this.ed.task || {};
      const w = Number(t.MaxWidth || 0), h = Number(t.MaxHeight || 0);
      if (!w && !h) return 'none';
      const hit = ED_RES_LIMITS.find(x => x.w === w && x.h === h);
      return hit ? hit.key : 'custom';
    },
    edSetResLimit(key) {
      const t = this.ed.task;
      if (key === 'none') { t.MaxWidth = null; t.MaxHeight = null; }
      else if (key !== 'custom') { const x = ED_RES_LIMITS.find(r => r.key === key); if (x) { t.MaxWidth = x.w; t.MaxHeight = x.h; } }
      else { t.MaxWidth = t.MaxWidth || t.Width || 1920; t.MaxHeight = t.MaxHeight || t.Height || 1080; }
      this.edChanged('width');
    },
    edSetCropMode(v) {
      this.ed.task.Cropping.CropMode = Number(v);
      this.edChanged('crop');
    },
    edSetPadMode(v) {
      const p = this.ed.task.Padding || (this.ed.task.Padding = { Color: 'black', Mode: 0, X: 0, Y: 0, W: 0, H: 0, Bottom: 0, Right: 0 });
      p.Mode = Number(v);
      if (!p.Mode) { p.X = 0; p.Y = 0; p.Bottom = 0; p.Right = 0; }
      this.edChanged('pad');
    },
    edSizeText(w, h, parX, parY) {
      if (!w || !h) return '—';
      const dw = Math.round(w * (Number(parX) || 1) / (Number(parY) || 1));
      const ar = (dw / h).toFixed(2);
      return `${w}×${h}` + (dw !== Number(w) ? ` → ${dw}×${h}` : '') + ` · ${ar}:1`;
    },
    // --- filtry: objekty {DisplayName, Key/ShortName} – editor pracuje s klíčem, Manager doplní název z katalogu
    edFilterKey(obj, field = 'Key') { return (obj && (obj[field] || obj.Key || obj.ShortName)) || ''; },
    edSetFilterObj(prop, key, field = 'Key') {
      this.ed.task[prop] = { DisplayName: key, [field]: key };
      this.edChanged('');
    },
    edFilterList(kind) { return (this.edOpts && this.edOpts.filters && this.edOpts.filters[kind]) || []; },
    edSetDeint(v) {
      const t = this.ed.task;
      t.DeinterlaceFilter = Number(v);
      if (t.DeinterlaceFilter && !t.CombDetect) t.CombDetect = 2;
      t.DeinterlacePreset = { DisplayName: 'Default', ShortName: 'default' };
      this.edChanged('');
    },
    edSetDenoise(v) {
      const t = this.ed.task;
      t.Denoise = Number(v);
      t.DenoisePreset = t.Denoise === 3 ? { DisplayName: 'Default', ShortName: 'default' } : { DisplayName: 'Medium', ShortName: 'medium' };
      t.DenoiseTune = { DisplayName: 'None', ShortName: 'none' };
      this.edChanged('');
    },
    edSetSharpen(v) {
      const t = this.ed.task;
      t.Sharpen = Number(v);
      t.SharpenPreset = { DisplayName: 'Medium', Key: 'medium' };
      t.SharpenTune = { DisplayName: 'None', Key: 'none' };
      this.edChanged('');
    },
    edInterlaceFix() {
      // doporučení: prokládaný zdroj → filtr podle Nastavení → Příprava (výchozí Bwdif, předvolba a detekce prokládání
      // Výchozí – 2.16.0-dev.15; dřív pevně Decomb)
      const t = this.ed.task;
      const c = this.deintCfg();
      t.DeinterlaceFilter = { yadif: 1, decomb: 2, bwdif: 3 }[c.filter] || 3;
      const po = this.deintPresetOpts(c.filter).find(o => o.k === c.preset) || { k: 'default' };
      t.DeinterlacePreset = { DisplayName: po.k === 'default' ? 'Default' : po.label, ShortName: po.k };
      t.CustomDeinterlaceSettings = '';
      t.CombDetect = { off: 0, default: 2, permissive: 3, fast: 4 }[c.comb] ?? 2;
      this.edChanged('');
    },
    // --- video
    async edSetVideoEncoder(id) {
      const t = this.ed.task;
      t.VideoEncoder = { ShortName: id };
      t.VideoPreset = null;
      t.VideoTunes = [];
      t.VideoProfile = { ShortName: 'auto' };
      t.VideoLevel = { ShortName: 'auto' };
      // předvolba kodéru jako v HandBrake GUI: medium / balanced, jinak prostřední z nabídky (2.16.0-dev.15, GUI-2.1.5c –
      // dřív zůstala prázdná)
      await this.edLoadEnc(id);
      for (let i = 0; i < 50 && (this.edEnc[id] || {}).loading; i++) await new Promise(r => setTimeout(r, 100));
      const ps = ((this.edEnc[id] || {}).presets) || [];
      if (this.ed.task === t && !t.VideoPreset && ps.length) {
        const def = ps.includes('medium') ? 'medium' : (ps.includes('balanced') ? 'balanced' : ps[Math.floor((ps.length - 1) / 2)]);
        t.VideoPreset = { ShortName: def };
      }
      if (this.ed.task === t) this.edChanged('');
    },
    edVideoTune() { const v = (this.ed.task.VideoTunes || [])[0]; return (v && v.ShortName) || 'none'; },
    edSetVideoTune(v) { this.ed.task.VideoTunes = (v && v !== 'none') ? [{ ShortName: v }] : []; this.edChanged(''); },
    edSetShort(prop, v) { this.ed.task[prop] = v ? { ShortName: v } : null; this.edChanged(''); },
    edEncWorkersText(v) {
      if (!v) return '';
      if (!v.hw) return '';
      return (v.workers && v.workers.length) ? this.t('ed_enc_workers', v.workers.join(', ')) : this.t('ed_enc_no_workers');
    },
    edFps() { const f = this.ed.task?.Framerate; return (f == null || f === '' || f === 0) ? 'auto' : String(f); },
    edSetFps(v) {
      const t = this.ed.task;
      if (v === 'auto') { t.Framerate = null; if (Number(t.FramerateMode) === 1) t.FramerateMode = 2; }
      else { t.Framerate = Number(v); if (Number(t.FramerateMode) === 2) t.FramerateMode = 1; }
      this.edChanged('');
    },
    // --- zvuk
    // Nabídka kodeků; se stopou a (2.16.0-dev.27): kopírování, které pro její zdroj nejde, je šedé, a u DTS-HD MA z disku
    // jde místo celé stopy zkopírovat jen její jádro DTS (pro HandBrake je to jiné číslo stopy – řeší edSetAudioEncoder)
    edAudioEncoders(a = null) {
      const fmt = Number(this.ed.task?.OutputFormat ?? 2);
      const key = fmt === 0 ? 'SupportsMP4' : (fmt === 3 ? 'SupportsWebM' : 'SupportsMkv');
      const list = (this.edOpts?.audio || []).filter(x => x[key] !== false);
      if (!a) return list;
      const tn = this.edAudioTn(a), s = this.edAudioSrcTrack({ ScannedTrack: { TrackNumber: tn } });
      return list.map(x => {
        if (!x.IsPassthru || x.ShortName === 'copy') return x;
        if (x.ShortName === 'copy:dts' && this.edDtsSrc[tn]) return { ...x, DisplayName: this.t('ed_aud_core_only') };
        const ok = (Number(x.Id) & 0x3fffffff & Number(s.Codec || 0)) || (x.ShortName === 'copy:pcm' && this.edIsPcmSrc(s));
        return ok ? x : { ...x, off: true };
      });
    },
    edAudioIsPass(tr) { return Boolean(tr && tr.Encoder && tr.Encoder.IsPassthru); },
    // --- 2.17.0-dev.2: mixdowny jako v HandBrake GUI – jen ty, které kodér umí a které jde ze zdrojové stopy vyrobit
    // (libhb hb_mixdown_has_codec_support + hb_mixdown_has_remix_support); zvolený zůstane v nabídce vždy
    edMixdowns(a) {
      const all = (this.edOpts && this.edOpts.mixdowns) || [];
      const enc = ((a && a.Encoder) || {}).ShortName || '';
      const ok = ((this.edOpts && this.edOpts.mix_enc) || {})[enc];
      const lay = this.edLayoutMask(this.edAudioSrcTrack(a));
      return all.filter(m => m.key === a.MixDown || m.key === 'none' || ((!ok || ok.includes(m.key)) && this.edRemixOk(m.key, lay)));
    },
    edLayoutMask(s) {
      // rozložení kanálů zdroje jako maska FFmpeg (worker_core.hb_source_layout_mask); 0 = neznámé
      const M = { mono: 0x4, stereo: 0x3, '2.1': 0xB, '3.0': 0x7, '3.0(back)': 0x103, '4.0': 0x107, quad: 0x33, 'quad(side)': 0x603, '3.1': 0xF,
                  '5.0': 0x37, '5.0(side)': 0x607, '4.1': 0x10F, '5.1': 0x3F, '5.1(side)': 0x60F, '6.0': 0x707, '6.0(front)': 0x6C3, hexagonal: 0x137,
                  '6.1': 0x70F, '6.1(back)': 0x13F, '6.1(front)': 0x6CB, '7.0': 0x637, '7.0(front)': 0x6C7, '7.1': 0x63F, '7.1(wide)': 0xFF,
                  '7.1(wide-side)': 0x6CF, octagonal: 0x737, downmix: 0x60000000 };
      const B = { FL: 0x1, FR: 0x2, FC: 0x4, LFE: 0x8, BL: 0x10, BR: 0x20, FLC: 0x40, FRC: 0x80, BC: 0x100, SL: 0x200, SR: 0x400 };
      const v = String((s || {}).ChannelLayout || '').trim().toLowerCase();
      if (M[v]) return M[v];
      const m = String((s || {}).ChannelLayout || '').match(/\(([A-Z]+(?:\+[A-Z]+)+)\)/);
      if (m && m[1].split('+').every(x => B[x])) return m[1].split('+').reduce((a, x) => a | B[x], 0);
      const d = String((s || {}).Description || '').match(/\b(\d\.\d) ch\b/);
      const D = { '1.0': 'mono', '2.0': 'stereo' };
      return d ? (M[D[d[1]] || d[1]] || 0) : 0;
    },
    edRemixOk(mix, lay) {
      if (!lay) return true;
      const has = (m) => (lay & m) === m;
      if (mix === '7point1_sdds' || mix === '5_2_lfe') return has(0x40) && has(0x80) && has(0x3);
      if (mix === '7point1') return has(0x637);
      if (mix === '6point1') return has(0x637) || has(0x707) || has(0x137);
      if (mix === '5point1') return has(0x103) || has(0x603) || has(0x33) || has(0x7);
      if (mix === '4point0') return has(0x107);
      if (mix === 'quad') return has(0x603) || has(0x33);
      if (mix === '3point0') return has(0x7);
      if (mix === 'dpl1' || mix === 'dpl2') return has(0x103) || has(0x603) || has(0x33) || (mix === 'dpl1' && lay === 0x60000000);
      if (mix === 'stereo') return lay.toString(2).split('1').length - 1 > 1;
      if (mix === 'left_only' || mix === 'right_only') return lay === 0x3;
      return true;
    },
    // --- 2.17.0-dev.2: zvukové filtry HandBrake 1.12 u převáděné stopy ([{Name, Preset, Tune, Custom}] jako v úloze)
    edAfAll() { return (this.edOpts && this.edOpts.afilters) || []; },
    edAfOf(a) { return Array.isArray(a && a.AudioFilters) ? a.AudioFilters : []; },
    edAfGet(a, name) { return this.edAfOf(a).find(f => f.Name === name) || null; },
    edAfTrack() { const i = this.ed.af; return (i >= 0 && this.ed.task) ? (this.ed.task.AudioTracks || [])[i] || null : null; },
    edAfTip(a) {
      const on = this.edAfOf(a);
      if (this.edAudioIsPass(a)) return this.t('ed_af_pass');
      if (!this.edAfAll().length && !on.length) return this.t('ed_af_hb_old', (this.edOpts || {}).hb_version || '?');
      return on.length ? this.t('ed_af_btn_n', on.map(f => this.t('ed_af_n_' + f.Name)).join(', ')) : this.t('ed_af_btn');
    },
    edAfOpen(i) { this.ed.af = i; },
    edAfSet(name, preset) {
      const a = this.edAfTrack();
      if (!a) return;
      const def = this.edAfAll().find(f => f.key === name) || {};
      const list = this.edAfOf(a).filter(f => f.Name !== name);
      if (preset && preset !== 'off') {
        const old = this.edAfGet(a, name) || {};
        list.push({ Name: name, Preset: preset, Tune: name === 'acompressor' ? (old.Tune || '') : '',
                    Custom: preset === 'custom' ? (old.Custom || def.default || '') : '' });
      }
      // pořadí jako v HandBrake (tak se filtry i použijí)
      const order = this.edAfAll().map(f => f.key);
      list.sort((x, y) => order.indexOf(x.Name) - order.indexOf(y.Name));
      if (list.length) a.AudioFilters = list; else delete a.AudioFilters;
      this.edChanged('');
    },
    edAfSetField(name, field, v) {
      const f = this.edAfGet(this.edAfTrack(), name);
      if (!f) return;
      f[field] = field === 'Tune' && v === 'none' ? '' : String(v || '').trim();
      if (field === 'Custom' && !f.Custom) { this.edAfSet(name, 'off'); return; }
      this.edChanged('');
    },
    edAfClear() {
      const a = this.edAfTrack();
      if (a && a.AudioFilters) { delete a.AudioFilters; this.edChanged(''); }
    },
    edAfPresetName(p) { const k = 'ed_af_p_' + p; const s = this.t(k); return s === k ? p.charAt(0).toUpperCase() + p.slice(1) : s; },
    edHas112(kind) { return this.edFilterList(kind).length > 0; },
    // --- 2.16.0-dev.14 (R14): doplňky HB Clusteru – úloha → preset → Nastavení, u každé stopy a kroku značka původu
    origBadge(o) {
      const k = o === 'preset' ? 'preset' : (o === 'manual' ? 'manual' : 'settings');
      return { cls: 'hb-orig-' + k, ico: k === 'preset' ? 'stack' : (k === 'manual' ? 'pencil' : 'cog'),
               label: this.t('orig_' + k), tip: this.t('orig_' + k + '_tip') };
    },
    // Doplněk úlohy: {v: hodnota, o: původ, s: hodnota v Nastavení, p: hodnota z presetu (null = preset ji nemá)}.
    // Ruční volba v editoru (ed.addonsSet) má přednost hned, než odpoví Manager.
    edAddon(key) {
      const m = ((this.ed.m || {}).addons || {})[key] || { v: null, o: 'settings', s: null, p: null };
      const set = this.ed.addonsSet || {};
      if (Object.prototype.hasOwnProperty.call(set, key)) return { ...m, v: set[key], o: 'manual' };
      return m;
    },
    edSetAddon(key, val) {
      // val: true / false = ruční volba, 'auto' = zpět podle presetu nebo Nastavení
      const set = { ...(this.ed.addonsSet || {}) };
      if (val === 'auto') delete set[key]; else set[key] = val;
      this.ed.addonsSet = set;
      this.edChanged('');
    },
    edTrackSound(a) {                                      // komentář / zvukový popis poznaný podle zvuku (stopa zdroje)
      return (((this.edSti || {}).HBC || {}).AudioRole || {})[String(((a || {}).ScannedTrack || {}).TrackNumber || '')] || '';
    },
    edTrackHelp(k) {                                       // „?“ u tlačítek pod seznamem stop
      const out = [[this.t('ed_trk_rules'), this.t('ed_trk_rules_tip')]];
      if ((((this.state.settings || {}).prep_track_rules || {}).langs || []).length) out.unshift([this.t('ed_trk_left_langs', this.edLeft(k, 'langs').length), this.t('ed_trk_left_langs_tip')]);
      return out;
    },
    edAddonFollows(key) {
      // popis, čím se doplněk řídí, když ho uživatel nezmění („podle presetu“ / „podle Nastavení“)
      const a = this.edAddon(key);
      return this.t(a.p !== null && a.p !== undefined ? 'ed_addon_by_preset' : 'ed_addon_by_settings');
    },
    // Stopa zdroje je LPCM / PCM (Blu-ray LPCM hlásí HandBrake 1.11 jako kodek 0x20000 „BD LPCM“, DVD 0x1000, MKV „PCM“)
    edIsPcm(a) { return this.edIsPcmSrc(this.edAudioSrcTrack(a)); },
    // Zdrojová stopa, kterou přehraje skoro každá televize (AC3, E-AC3, AAC) – záložní AC3 k ní netřeba (2.16.0-dev.30)
    edIsCompatSrc(s) {
      const c = Number((s || {}).Codec || 0);
      if (c & (0x800 | 0x1000000 | 0x4000 | 0x8000 | 0x10000 | 0x400000 | 0x800000)) return !(c & (0x2000 | 0x40000 | 0x2000000));   // = worker_core.HB_ACODEC_FAMILIES
      return /\((AC3|E-?AC3|AAC[^)]*)\)/i.test(String((s || {}).Description || ''));
    },
    edIsPcmSrc(s) {
      const c = Number((s || {}).Codec || 0);
      return Boolean((c & 0x1000) || (c & 0x10000000) || /\bL?PCM\b/i.test(String((s || {}).Description || '')));
    },
    // Volba u stopy LPCM: keep = LPCM 1:1, conv = převést (záložní kodér nebo zvolený kodér)
    edLpcmMode(a) {
      const sn = String((a && a.Encoder && a.Encoder.ShortName) || '');
      if (sn === 'copy') return this.edAddon('lpcm').v ? 'keep' : 'conv';
      return sn === 'copy:pcm' ? 'keep' : 'conv';
    },
    edLpcmOrigin(a) {
      const sn = String((a && a.Encoder && a.Encoder.ShortName) || '');
      return sn === 'copy' ? this.edAddon('lpcm').o : 'manual';
    },
    edLpcmAuto(a) { return String((a && a.Encoder && a.Encoder.ShortName) || '') === 'copy'; },
    edSetLpcmMode(a, i, mode) {
      if (mode === 'drop') { this.edTrackRemove(this.ed.task.AudioTracks, i); return; }
      if (mode === 'auto') a.Encoder = { ShortName: 'copy' };
      else if (mode === 'keep') a.Encoder = { ShortName: 'copy:pcm' };
      else { a.Encoder = { ShortName: 'ac3' }; a.Bitrate = 0; a.MixDown = ''; }
      this.edChanged('');
    },
    // Co ze stopy LPCM vznikne (řádek pod volbou): 1:1, převod zvoleným kodekem, nebo vynechání, když tentýž zdroj už
    // převádí jiná stopa (záložní AC3) a LPCM 1:1 je vypnuté – HandBrake by jinak udělal druhou stejnou stopu
    edLpcmResult(a, i) {
      const mode = this.edLpcmMode(a);
      const src = this.edAudioSrcVals(a);
      if (mode === 'keep') return this.t('ed_lpcm_res_keep', src.mix || '');
      if (!this.edLpcmAuto(a)) return '';
      const tn = Number((a.ScannedTrack || {}).TrackNumber);
      const sib = (this.ed.task.AudioTracks || []).findIndex((x, j) => j !== i && Number((x.ScannedTrack || {}).TrackNumber) === tn && !this.edAudioIsPass(x));
      if (sib >= 0) return this.t('ed_lpcm_res_drop', this.edAudioNo(sib));
      const fb = (this.ed.task.AudioFallbackEncoder || {}).ShortName || 'ac3';
      const e = (this.edOpts?.audio || []).find(x => x.ShortName === fb);
      return this.t('ed_lpcm_res_fallback', (e && e.DisplayName) || fb.toUpperCase());
    },
    // Záložní AC3 přidaná podle pravidel stop (Nastavení nebo preset): štítek a původ u stopy
    edTrackRole(a) { return (a && a.HBC && a.HBC.role) || ''; },
    edTrackRoleOrigin(a) { return (a && a.HBC && a.HBC.o) || 'settings'; },
    // Souhrn „Co vznikne“: doplňky HB Clusteru jako štítky se značkou původu
    edSumAddons() {
      const out = [];
      const yes = (v) => this.t(v ? 'ed_addon_on_short' : 'ed_addon_off_short');
      const pcm = (this.ed.task.AudioTracks || []).filter(a => this.edIsPcm(a) && this.edTrackRole(a) !== 'ac3');
      if (pcm.length) {
        const keep = pcm.filter(a => this.edLpcmMode(a) === 'keep').length;
        const a0 = pcm[0];
        out.push({ k: 'lpcm', text: this.t('ed_addon_lpcm') + ': ' + (keep ? this.t('ed_addon_lpcm_n', keep) : yes(false)), o: this.edLpcmOrigin(a0) });
      }
      const dts = (this.ed.task.AudioTracks || []).map((_, i) => this.edDtsState(i)).filter(Boolean);
      if (dts.length) {
        out.push({ k: 'dts', text: this.t('ed_addon_dts') + ': ' + yes(!dts.includes('split')), o: (dts.includes('split') ? 'keep_both' : 'merge') === this.ed.m.dts_setting && !(this.ed.addonsSet || {}).dts ? (this.edAddon('dts').o === 'preset' ? 'preset' : 'settings') : 'manual' });
      }
      const fb = (this.ed.task.AudioTracks || []).filter(a => this.edTrackRole(a) === 'ac3');
      out.push({ k: 'ac3', text: this.t('ed_addon_ac3') + ': ' + (fb.length ? this.t('ed_addon_ac3_n', fb.length) : yes(false)), o: fb.length ? this.edTrackRoleOrigin(fb[0]) : ((this.ed.m || {}).ac3_origin || 'settings') });
      out.push({ k: 'forced', text: this.t('ed_addon_forced') + ': ' + yes(this.edAddon('forced').v), o: this.edAddon('forced').o });
      out.push({ k: 'clean', text: this.t('ed_addon_clean') + ': ' + yes(this.edAddon('clean').v), o: this.edAddon('clean').o });
      return out;
    },
    // --- odchylky od Nastavení na kartě úlohy (Fronta, Dokončené): krátký štítek + celý důvod v popisku
    jobDevs(j) {
      return ((j && j.devs) || []).filter(d => d && d.k).map((d, n) => {
        const p = d.p || {};
        const key = 'dev_' + d.k + (p.why ? '_' + p.why : '');
        const cut = d.k === 'short';                                             // film kratší než zdroj (2.19.0-dev.7)
        const short = cut ? this.t('dev_short_s', p.s < 60 ? p.s + ' s' : this.durText(p.s)) : this.t(key + '_s', p.free_gb, p.need_gb, p.n, p.m, p.rc, p.w);
        const long = d.k === 'gap' ? this.jobGapText(p) : d.k === 'hole' ? this.jobHoleText(p) : cut ? this.t(key, p.a, p.b) : this.t(key, p.free_gb, p.need_gb, p.n, p.m, p.rc, p.w);
        const ob = d.o ? this.origBadge(d.o) : null;
        return { k: 'd' + n + d.k, short, tip: long + (ob ? '\n' + ob.tip : ''), ob, info: Boolean(d.info), pm: d.k === 'premux_skip' };
      });
    },
    // „eng:AC3,cze:DTS“ od workeru → „angličtina AC3, čeština DTS“
    devTracks(s) {
      return String(s || '').split(',').filter(Boolean).map(x => { const [l, ...c] = x.split(':'); return this.prepLangFull(l) + ' ' + c.join(':'); }).join(', ');
    },
    secTxt(s) { return Number(s || 0).toLocaleString(this.uiLang === 'cs' ? 'cs-CZ' : 'en-US', { maximumFractionDigits: Number(s) < 10 ? 1 : 0 }); },
    // Mezera uprostřed kopírovaného zvuku (2.19.0-dev.5): která stopa, kde a jak dlouhá
    jobHoleText(p) {
      if (p.why === 'lost' || p.why === 'skip') return this.t('hole_' + p.why, p.n, p.t);
      if (p.why === 'moved') return this.t('hole_moved', this.devTracks(p.k), p.s);
      const key = p.n > 1 ? 'hole_src_more' : p.t ? 'hole_src_one' : p.s ? 'hole_src_len' : 'hole_src';
      return [this.t(key, this.devTracks(p.k), this.secTxt(p.s), p.t, p.n), this.t('hole_fix'), p.r ? this.t('hole_again') : ''].filter(Boolean).join(' ');
    },
    // Zvuk, který ve zdroji začíná pozdě (2.18.0-dev.5): co worker udělal se kterou stopou
    jobGapText(p) {
      const list = (s) => this.devTracks(s);
      if (p.why === 'fail') return this.t('dev_gap_fail', p.t, list(p.k), this.t('gap_err_' + (p.c || 'check')));
      return [this.t('dev_gap_fill', p.t), ...['f', 'e', 'a', 'k'].filter(k => p[k]).map(k => this.t('gap_did_' + k, list(p[k])).replace(/^./, x => x.toUpperCase()))].join(' ');
    },
    // Čekající úloha z disku se zapnutým Smart Pre-Muxem: dostane ji jen worker s Lokálním diskem – když teď žádný online
    // není, karta řekne proč čeká a nabídne „Převést bez Pre-Muxu“ (2.16.0-dev.14, R5 A)
    jobPremuxWait(j) {
      if (!j || j.status !== 'WAITING' || !j.is_disc_source || j.no_premux) return false;
      if (!(this.state.settings && this.state.settings.smart_premux)) return false;
      return !(this.state.workers || []).some(w => w.is_online && w.is_enabled && w.use_local_temp);
    },
    // Hotový film z plného workeru přebírá nebo už drží jiný (2.20.0-dev.8, handover.py)
    jobHand(j) {
      if (!j || !['WAITING_DISK', 'COPYING'].includes(j.status)) return null;
      if (j.hand) return { t: this.t('hand_now', j.hand.to, j.hand.pct), tip: this.t('hand_now_tip', j.worker_name, j.hand.to) };
      return j.enc_worker && j.enc_worker !== j.worker_name ? { t: this.t('hand_by', j.enc_worker), tip: this.t('hand_by_tip', j.enc_worker, j.worker_name) } : null;
    },
    // Zdroj není celý (2.20.0-dev.7, source_check.py): ještě se kopíruje – kolik procent už ho je, nebo se nestáhl – kolik chybí. have 0 = neví se.
    cutText(c) {
      if (c.grow) return c.have ? this.t('cut_grow', Math.min(99, Math.floor(100 * c.have / c.want))) : this.t('cut_grow0');
      return c.have ? this.t('cut_miss', this.formatBytes(c.want - c.have), this.formatBytes(c.want)) : this.t('cut_miss0');
    },
    jobCut(j) {
      const c = j && j.cut;
      if (!c) return null;
      const k = c.ok ? 'ok' : c.grow ? 'grow' : 'miss';
      return { t: this.cutText(c), ico: k === 'grow' ? 'copy' : 'alert', tone: k === 'miss' ? 'amber' : 'sky', tip: this.t('q_cut_' + k + '_tip'), ask: k === 'miss' };
    },
    async jobCutOk(j) {
      if (this.cutArm !== j.id) { this.cutArm = j.id; clearTimeout(this._cutT); this._cutT = setTimeout(() => { this.cutArm = null; }, 4000); return; }
      this.cutArm = null;
      await this.jobAction(j.id, 'cut_ok');
    },
    async jobNoPremux(j, on = true) {
      if (!j) return;
      if (on && this.noPremuxArm !== j.id) { this.noPremuxArm = j.id; clearTimeout(this._noPremuxT); this._noPremuxT = setTimeout(() => { this.noPremuxArm = null; }, 4000); return; }
      this.noPremuxArm = null;
      await this.jobAction(j.id, on ? 'no_premux' : 'premux_on');
    },
    edAudioAdd() {
      const src = this.edAudioMenu();
      if (!src.length) return;
      const used = this.ed.task.AudioTracks.map(a => this.edAudioTn(a));       // první stopa zdroje, která v úloze ještě není
      const tn = (src.find(s => !used.includes(s.tn)) || src[0]).tn;
      this.ed.task.AudioTracks.push({ ScannedTrack: { TrackNumber: tn }, Encoder: { ShortName: 'copy', IsPassthru: true }, MixDown: '', Bitrate: 0,
        SampleRate: 0, EncoderRateType: 0, Quality: null, Gain: 0, DRC: 0, TrackName: (this.edSti.AudioTracks.find(x => Number(x.TrackNumber) === tn) || {}).Name || '' });
      this.edChanged('');
    },
    edTrackRemove(list, i) {
      // zvuk: se sloučenou DTS-HD MA zmizí i její skryté jádro (2.16.0-dev.15, AUD-5.2 – dřív ve výsledku zůstalo)
      const audio = Boolean(this.ed.task && list === this.ed.task.AudioTracks);
      const rm = [i];
      if (audio && this.ed.dtsMode === 'merge') {
        const p = ((this.ed.m?.dts?.pairs) || []).find(q => q.full === i && q.index !== i);
        if (p) rm.push(p.index);
      }
      if (audio) this.edAudioDrop(rm); else list.splice(i, 1);
      this.edChanged('');
    },
    // Vyřadí řádky zvuku a přečísluje dvojice DTS (ty, kterým řádek zmizel, končí)
    edAudioDrop(rm) {
      const list = this.ed.task.AudioTracks;
      const left = [...list.keys()].filter(k => !rm.includes(k));
      [...rm].sort((x, y) => y - x).forEach(k => list.splice(k, 1));
      const d = this.ed.m && this.ed.m.dts;
      if (d && Array.isArray(d.pairs)) {
        d.pairs = d.pairs.filter(q => !rm.includes(q.index) && !(q.full != null && rm.includes(q.full)));
        if (!d.pairs.some(q => q.full != null)) this.ed.dtsMode = this.ed.m.dts_setting || this.ed.dtsMode;    // nic zvlášť = zase podle Nastavení
      }
      this.edRemapDts(left);
    },
    edTrackMove(list, i, d) {
      let j = i + d;
      const audio = Boolean(this.ed.task && list === this.ed.task.AudioTracks);
      // zvuk: šipky posouvají viditelné řádky, sloučené jádro DTS jde se svou DTS-HD MA (2.16.0-dev.15, AUD-5.2 –
      // dřív se jádro od dvojice odtrhlo); stejně jako přetažení (edTrkApplyOrder)
      if (audio && this.ed.dtsMode === 'merge') {
        const vis = [...list.keys()].filter(k => !this.edAudioHidden(k));
        const a = vis.indexOf(i);
        const b = a + d;
        if (a < 0 || b < 0 || b >= vis.length) return;
        [vis[a], vis[b]] = [vis[b], vis[a]];
        this.edTrkApplyOrder('audio', vis);
        return;
      }
      // zvuk: sloučené jádro DTS (skrytý řádek) se přeskočí
      if (audio) while (j >= 0 && j < list.length && this.edAudioHidden(j)) j += d;
      if (j < 0 || j >= list.length) return;
      const order = [...list.keys()];
      order.splice(j, 0, order.splice(i, 1)[0]);
      const x = list.splice(i, 1)[0];
      list.splice(j, 0, x);
      if (audio) this.edRemapDts(order);
      this.edChanged('');
    },
    // 2.16.0-dev.8: po přesunu zvukových stop (šipky, přetažení) přečíslovat dvojice DTS hned – závorky a štítky
    // „jádro stopy N“ sedí ještě před odpovědí Manageru (ta je pak spočítá znovu). order[nová poloha] = původní index.
    edRemapDts(order) {
      const d = this.ed.m && this.ed.m.dts;
      if (!d || !Array.isArray(d.pairs)) return;
      const pos = {};
      order.forEach((o, n) => { pos[o] = n; });
      d.pairs = d.pairs.map(p => ({ ...p, index: pos[p.index] ?? p.index, full: p.full == null ? p.full : (pos[p.full] ?? p.full) }));
    },
    edAudioSrcLabel(a) {
      if (!a) return '';
      let d = String(a.Description || a.Language || '');
      // na disku i s jádrem (2.16.0-dev.27); text jako v Přípravě (2.16.0-dev.31, dřív „+ Core“)
      if (this.edDtsSrc[String(a.TrackNumber)]) d = d.replace(/\((DTS[^,)]*)/, (_, c) => '(' + c + ' ' + this.t('prep_audio_core_merged'));
      return `${a.TrackNumber}: ${d}` + (a.Name ? ` – ${a.Name}` : '');
    },
    edSetAudioEncoder(tr, id) {
      const src = this.edDtsSrc[this.edAudioTn(tr)];
      if (src) {
        // DTS-HD MA z disku: „jen jádro“ je v HandBrake jiná stopa, všechno ostatní se dělá z celé bezztrátové
        const list = this.ed.task.AudioTracks, full = this.edAudioTn(tr), p = this.edDtsFullOf(list.indexOf(tr));
        if (p && !['copy', 'copy:dtshd'].includes(id) && (id === 'copy:dts' || this.ed.dtsMode === 'merge')) this.edAudioDrop([p.index]);
        // sloučení by samotné jádro vyřadilo, když úloha kopíruje jinou DTS-HD MA téhož jazyka
        if (id === 'copy:dts' && list.some((a, k) => a !== tr && this.edDtsState(k))) this.edDtsExplicit(list.indexOf(tr));
        tr.ScannedTrack = { TrackNumber: id === 'copy:dts' ? src.core : full };
      }
      tr.Encoder = { ShortName: id, IsPassthru: id.startsWith('copy') };
      tr.Bitrate = 0;
      tr.MixDown = '';
      if (tr.Encoder.IsPassthru) delete tr.AudioFilters;
      this.edChanged('');
    },
    // Jiná stopa zdroje (2.16.0-dev.27): kopírovaná se kopíruje dál, převáděná dostane mix a datový tok podle nového zdroje,
    // název převzatý ze zdroje se vymění a s hlavní stopou jdou i její zvlášť uložené jádro a záložní AC3
    edSetAudioSrc(tr, value) {
      const list = this.ed.task.AudioTracks;
      const tn = Number(value), old = this.edAudioTn(tr);
      const was = this.edAudioSrcTrack(tr), now = (this.edSti.AudioTracks || []).find(x => Number(x.TrackNumber) === tn) || {};
      const row = list.indexOf(tr), fb = this.edTrackRole(tr) === 'ac3';
      const move = (a, n) => {
        a.ScannedTrack = { TrackNumber: n };
        if (this.edAudioIsPass(a)) a.Encoder = { ShortName: 'copy', IsPassthru: true };
        else if (was.ChannelLayout !== now.ChannelLayout) { a.MixDown = ''; a.Bitrate = 0; }
      };
      const pair = this.edDtsFullOf(row);
      if (!fb && !list.some((a, k) => k !== row && this.edTrackRole(a) !== 'ac3' && (!pair || k !== pair.index) && this.edAudioTn(a) === old)) {
        list.filter(a => a !== tr && this.edTrackRole(a) === 'ac3' && this.edAudioTn(a) === old).forEach(a => move(a, tn));
      }
      if ((tr.TrackName || '') === (was.Name || '')) tr.TrackName = now.Name || '';
      const core = (this.edDtsSrc[tn] || {}).core;
      if (pair && core) { list[pair.index].ScannedTrack = { TrackNumber: core }; list[pair.index].Encoder = { ShortName: 'copy:dts', IsPassthru: true }; }
      move(tr, tn);
      if (pair && !core) this.edAudioDrop([pair.index]);
      this.edChanged('');
    },
    // --- 2.16.0-dev.27: DTS-HD MA a její jádro DTS = na disku jedna stopa. HandBrake z ní dělá dvě čísla (m.dts.src:
    // číslo DTS-HD MA → {core, bytes}); nabídka ukazuje jednu a co s ní, říká kodek.
    edAudioTn(a) {
      // číslo stopy pro nabídku: jádro se ukáže pod svou DTS-HD MA
      const tn = Number(((a && a.ScannedTrack) || {}).TrackNumber);
      return Number(Object.keys(this.edDtsSrc).find(k => this.edDtsSrc[k].core === tn)) || tn;
    },
    edAudioMenu(a = null) {
      const core = Object.values(this.edDtsSrc).map(x => x.core), cur = Number(((a && a.ScannedTrack) || {}).TrackNumber);
      // jádro jako zdroj převodu (úloha z HandBrake GUI) – nabídka ho ukáže jen u té stopy, ať je vidět, z čeho se dělá
      const own = a && core.includes(cur) && (a.Encoder || {}).ShortName !== 'copy:dts';
      return (this.edSti.AudioTracks || []).filter(s => !core.includes(Number(s.TrackNumber)) || (own && Number(s.TrackNumber) === cur))
        .map(s => ({ tn: Number(s.TrackNumber), label: this.edAudioSrcLabel(s) }));
    },
    edAudioSrcValue(a) {
      const cur = Number(((a && a.ScannedTrack) || {}).TrackNumber);
      return (a.Encoder || {}).ShortName === 'copy:dts' ? this.edAudioTn(a) : cur;
    },
    // Co bude s jádrem: 'in' = jedna stopa a jádro v ní, 'split' = jádro navíc jako další stopa, '' = netýká se
    edDtsState(i) {
      const a = (this.ed.task.AudioTracks || [])[i];
      if (this.edDtsFullOf(i)) return this.ed.dtsMode === 'merge' ? 'in' : 'split';
      const sn = ((a || {}).Encoder || {}).ShortName;
      return ['copy', 'copy:dtshd'].includes(sn) && (this.edDtsSrc[this.edAudioTn(a)] || /DTS(-HD|:X)/i.test(this.edAudioSrcTrack(a).Description || '')) ? 'in' : '';
    },
    edDtsCanSplit(i) { return this.edDtsState(i) === 'in' && Boolean(this.edDtsFullOf(i) || this.edDtsCoreTn(this.ed.task.AudioTracks[i])); },
    // číslo stopy s jádrem: na disku podle struktury, v MKV jádro, které uživatel před chvílí sloučil (dtsWas)
    edDtsCoreTn(a) { const tn = this.edAudioTn(a); return (this.edDtsSrc[tn] || {}).core || this.ed.dtsWas[tn] || 0; },
    edDtsBytes(i) {
      const s = this.edDtsSrc[this.edAudioTn(this.ed.task.AudioTracks[i])], p = this.edDtsFullOf(i);
      const n = (s && s.bytes) || (p ? (this.ed.m.dts.save_bytes || 0) / Math.max(1, this.ed.m.dts.pairs.length) : 0);
      return n ? this.edFmtBytes(n) : '';
    },
    // Sloučení platí pro celou úlohu (worker jádra vynechá sám). Když má být u některé stopy jádro zvlášť, musí v seznamu
    // být vidět přesně to, co vznikne: skrytá jádra ostatních stop z úlohy pryč a režim „zvlášť“
    edDtsExplicit(i) {
      const list = this.ed.task.AudioTracks, tr = list[i];
      if (this.ed.dtsMode === 'merge') {
        const rm = ((this.ed.m?.dts?.pairs) || []).filter(q => q.full != null && q.full !== i).map(q => q.index);
        this.edAudioDrop(rm);
        this.ed.dtsMode = 'keep_both';
      }
      return list.indexOf(tr);
    },
    edDtsSplit(i) {
      const list = this.ed.task.AudioTracks, tr = list[i], core = this.edDtsCoreTn(tr);
      i = this.edDtsExplicit(i);
      if (!this.edDtsFullOf(i) && core) {
        list.splice(i + 1, 0, { ScannedTrack: { TrackNumber: core }, Encoder: { ShortName: 'copy:dts', IsPassthru: true }, MixDown: '', Bitrate: 0,
          SampleRate: 0, EncoderRateType: 0, Quality: null, Gain: 0, DRC: 0, TrackName: tr.TrackName || '' });
        const d = this.ed.m.dts;
        d.pairs = (d.pairs || []).map(q => ({ ...q, index: q.index > i ? q.index + 1 : q.index, full: q.full > i ? q.full + 1 : q.full })).concat([{ index: i + 1, full: i, track: core }]);
      }
      this.edChanged('');
    },
    edDtsMerge(i) {
      const p = this.edDtsFullOf(i), list = this.ed.task.AudioTracks;
      if (p) {
        this.ed.dtsWas = { ...this.ed.dtsWas, [this.edAudioTn(list[i])]: Number((list[p.index].ScannedTrack || {}).TrackNumber) };
        this.edAudioDrop([p.index]);
      }
      this.edChanged('');
    },
    // Záložní AC3 jedním kliknutím (2.16.0-dev.27): jen u stopy, kterou každá televize nepřehraje a která AC3 ještě nemá
    edNeedsAc3(a, i) {
      const sn = ((a || {}).Encoder || {}).ShortName || '';
      if (this.edTrackRole(a) === 'ac3' || !/^(copy|copy:(dts|dtshd|truehd|flac|alac|pcm)|flac\d*|alac\d*|pcm\d*|truehd)$/.test(sn)) return false;
      if (sn === 'copy' && this.edIsCompatSrc(this.edAudioSrcTrack(a))) return false;   // AC3 / E-AC3 / AAC zkopíruje tak, jak je (2.16.0-dev.30)
      const p = this.edDtsPairOf(i);
      if (p && p.full != null) return false;
      const tn = this.edAudioTn(a), mate = ((this.edSti.HBC || {}).AudioCore) || {};
      return !this.ed.task.AudioTracks.some(b => b !== a && /^(ac3|eac3|copy:ac3|copy:eac3|\w*aac|copy:aac)$/.test((b.Encoder || {}).ShortName || '')
        && (this.edAudioTn(b) === tn || (mate[String(tn - 1)] === 'truehd' && this.edAudioTn(b) === tn - 1)));
    },
    edAddAc3(a, i) {
      const p = this.edDtsFullOf(i), at = Math.max(i, p ? p.index : i) + 1;
      const list = this.ed.task.AudioTracks;
      list.splice(at, 0, { ScannedTrack: { TrackNumber: this.edAudioTn(a) }, Encoder: { ShortName: 'ac3' }, MixDown: '', Bitrate: 0, SampleRate: 0,
        EncoderRateType: 0, Quality: null, Gain: 0, DRC: 0, TrackName: 'Compatibility Track', HBC: { role: 'ac3', o: 'manual' } });
      const d = this.ed.m && this.ed.m.dts;
      if (d && Array.isArray(d.pairs)) d.pairs = d.pairs.map(q => ({ ...q, index: q.index >= at ? q.index + 1 : q.index, full: q.full >= at ? q.full + 1 : q.full }));
      this.edChanged('');
    },
    edPassthruOn(short) { return (this.ed.task.AudioPassthruOptions || []).some(x => (x.ShortName || x) === short); },
    edTogglePassthru(short) {
      const t = this.ed.task;
      const cur = (t.AudioPassthruOptions || []).map(x => x.ShortName || x);
      t.AudioPassthruOptions = (cur.includes(short) ? cur.filter(x => x !== short) : cur.concat([short])).map(x => ({ ShortName: x }));
      this.edChanged('');
    },
    edDtsPairOf(i) { return ((this.ed.m?.dts?.pairs) || []).find(p => p.index === i) || null; },
    // Závorka „+“ mezi DTS-HD MA a jeho jádrem (2.16.0-dev.8): každá dvojice ve vlastní dráze vlevo od čísla stopy
    // Každá dvojice svou barvou, dráhy vedle sebe s větším odstupem, dráha se použije znovu, kde
    // se závorky nepřekrývají; kde vodorovná čára jiné dvojice kříží svislou, je svislá přerušená (nejsou spojené)
    edDtsGut(i) {
      const L = this.edDtsLanes;
      const out = [];
      for (const p of L) {
        const x = (0.9 + p.lane * 1.15) + 'em';
        const c = p.color;
        const through = i > p.a && i < p.b;
        const crossed = through && L.some(q => q !== p && q.lane < p.lane && (q.a === i || q.b === i));
        if (i === p.a) out.push({ k: 'va' + p.k, cls: 'hb-dts-v', style: { left: x, top: '50%', bottom: 0, background: c } });
        if (i === p.b) out.push({ k: 'vb' + p.k, cls: 'hb-dts-v', style: { left: x, top: 0, height: '50%', background: c } });
        if (through && !crossed) out.push({ k: 'vm' + p.k, cls: 'hb-dts-v', style: { left: x, top: 0, bottom: 0, background: c } });
        if (through && crossed) {
          out.push({ k: 'vt' + p.k, cls: 'hb-dts-v', style: { left: x, top: 0, height: 'calc(50% - 0.55em)', background: c } });
          out.push({ k: 'vu' + p.k, cls: 'hb-dts-v', style: { left: x, top: 'calc(50% + 0.55em)', bottom: 0, background: c } });
        }
        if (i === p.a || i === p.b) out.push({ k: 'h' + p.k + '_' + i, cls: 'hb-dts-h', style: { left: x, right: '0.15em', top: 'calc(50% - 1px)', background: c } });
        const kb = Math.floor((p.a + p.b + 1) / 2);          // „+“ na hranici řádků u středu závorky (nikdy na křížení)
        if (i === kb - 1) out.push({ k: 'p' + p.k, cls: 'hb-dts-plus', t: '+', style: { left: x, top: '100%', borderColor: c, color: c } });
      }
      return out;
    },
    edDtsColorOf(i) { const p = this.edDtsPairsAll.find(x => x.full === i || x.core === i); return p ? p.color : ''; },
    edDtsChipStyle(i) {
      const c = this.edDtsColorOf(i);
      return c ? { color: c, borderColor: c, background: c + '22' } : {};
    },
    edDtsRowCls(i) {
      if (!this.edDtsHot) return '';
      return this.edDtsLanes.some(p => p.a === i || p.b === i) ? 'hb-dts-row-hot' : '';
    },
    // Pořadí stop přetažením (2.16.0-dev.8): Sortable jen přesune řádek, Vue ho vrátí a pořadí změní v datech
    edAudSortRef(el) { this.edTrkSortInit(el, 'audio'); },
    edSubSortRef(el) { this.edTrkSortInit(el, 'subs'); },
    edTrkSortInit(el, kind) {
      const prev = ED_SORT[kind];
      if (prev && prev.el === el) return;
      if (prev) { try { prev.s.destroy(); } catch (e) { /* nic */ } delete ED_SORT[kind]; }
      if (!el || typeof Sortable === 'undefined') return;
      let next = null;
      const s = new Sortable(el, {
        handle: '.hb-trk-handle', draggable: 'tr[data-i]', animation: 150, ghostClass: 'sortable-ghost', dragClass: 'sortable-drag',
        onStart: (evt) => { next = evt.item.nextSibling; },
        onEnd: (evt) => {
          const order = [...el.querySelectorAll('tr[data-i]')].map(tr => Number(tr.dataset.i));
          el.insertBefore(evt.item, next);
          if (evt.oldIndex !== evt.newIndex) this.edTrkApplyOrder(kind, order);
        }
      });
      ED_SORT[kind] = { el, s };
    },
    edTrkApplyOrder(kind, order) {
      const list = kind === 'audio' ? this.ed.task.AudioTracks : this.ed.task.SubtitleTracks;
      const seen = new Set();
      const idx = [];
      const push = (k) => { seen.add(k); idx.push(k); };
      for (const i of order) {
        if (seen.has(i) || i < 0 || i >= list.length) continue;
        if (kind === 'audio' && this.edAudioHidden(i)) continue;       // sloučené jádro jde se svou DTS-HD MA
        push(i);
        if (kind === 'audio') {
          for (let k = 0; k < list.length; k++) {
            if (!seen.has(k) && this.edAudioHidden(k) && (this.edDtsPairOf(k) || {}).full === i) push(k);
          }
        }
      }
      for (let k = 0; k < list.length; k++) if (!seen.has(k)) push(k);
      if (idx.every((k, n) => k === n)) return;
      const out = idx.map(k => list[k]);
      list.splice(0, list.length, ...out);
      if (kind === 'audio') this.edRemapDts(idx);
      this.edChanged('');
    },
    edSubShort(s) {
      const st = (s && s.SourceTrack) || {};
      if (st.IsFakeForeignAudioScanTrack) return this.t('ed_sub_fas');
      const base = s.IsSrtSubtitle ? ((s.SrtPath || '').split(/[\\/]/).pop()) : (st.LanguageCode || st.Language || 'und');
      const nm = s.Name || st.Name || '';
      return base + (nm ? ' · ' + nm : '') + (s.Forced ? ' · ' + this.t('ed_sub_forced') : (s.IsSrtSubtitle ? '' : this.edSubSrcForced({ ...st, Name: nm }))) + (s.Burned ? ' · ' + this.t('ed_sub_burn') : '');
    },
    // 2.16.0-dev.5: DTS-HD MA a jeho jádro jako jeden řádek „DTS-HD MA + Core“ (Rozdělit / Sloučit platí pro celou úlohu)
    edDtsFullOf(i) { return ((this.ed.m?.dts?.pairs) || []).find(p => p.full === i) || null; },
    edVideoRateText() {
      // kodér · RF 20 / 8000 kb/s; průměrný datový tok bez čísla → „chybí datový tok“ (2.16.0-dev.15, GUI-2.1.5b – dřív „undefined kb/s“)
      const t = this.ed.task || {};
      const enc = (t.VideoEncoder && t.VideoEncoder.DisplayName) || '';
      let rate;
      if (this.edIsCq) rate = this.edHasQuality ? (this.edQuality.name + ' ' + t.Quality) : '';
      else rate = Number(t.VideoBitrate) > 0 ? (t.VideoBitrate + ' kb/s') : this.t('ed_vid_no_bitrate');
      return [enc, rate].filter(Boolean).join(' · ');
    },
    edModNames(keys) {
      return [...new Set((keys || []).map(k => this.t('ed_mod_' + k) !== 'ed_mod_' + k ? this.t('ed_mod_' + k) : k))].join(', ');
    },
    presetChipTip(job) {
      // „(Modified)“: co je proti presetu upravené (2.16.0-dev.15, R8); úloha z HandBrake GUI podrobnosti nemá
      const mod = (job && job.preset_mod) || [];
      if (mod.length) return this.t('q_preset_mod_tip', job.preset_name, this.edModNames(mod));
      return (job && job.preset_name) || '';
    },
    edAudioCanMove(i, d) {
      // šipka jen tam, kde je kam posunout (skryté sloučené jádro DTS se nepočítá) – 2.16.0-dev.15, GUI-2.2.1b
      const list = (this.ed.task && this.ed.task.AudioTracks) || [];
      let j = i + d;
      while (j >= 0 && j < list.length && this.edAudioHidden(j)) j += d;
      return j >= 0 && j < list.length;
    },
    edAudioHidden(i) { const p = this.edDtsPairOf(i); return Boolean(p && p.full != null && this.ed.dtsMode === 'merge'); },
    edAudioNo(i) {
      // pořadí stopy ve výsledku – sloučené jádro DTS se nepočítá
      let n = 0;
      for (let k = 0; k <= i; k++) if (!this.edAudioHidden(k)) n++;
      return n;
    },
    edAudioSrcTrack(a) {
      const tn = Number((a && a.ScannedTrack || {}).TrackNumber);
      return (this.edSti.AudioTracks || []).find(x => Number(x.TrackNumber) === tn) || {};
    },
    edAudioCoreOf(a) {
      // Blu-ray z Nových úloh: na disku jedna stopa, HandBrake z ní dělá dvě (AC3 + TrueHD, DTS + DTS-HD MA)
      const m = ((this.edSti.HBC || {}).AudioCore) || {};
      const tn = String((a && a.ScannedTrack || {}).TrackNumber);
      return m[tn] && this.edAudioTn(a) === Number(tn) ? this.t('ed_aud_core_' + m[tn]) : '';       // DTS řekne nabídka kodeků
    },
    edAudioSrcVals(a) {
      // passthru: mix, vzorkování a datový tok zůstanou jako ve zdroji – ukázat je (jen pro čtení)
      const s = this.edAudioSrcTrack(a);
      const desc = String(s.Description || '');
      const ch = (desc.match(/(\d+\.\d)\s*ch/i) || [])[1] || '';
      const kb = Number((desc.match(/(\d+)\s*kbps/i) || [])[1] || 0) || Math.round(Number(s.Bitrate || 0) / 1000);
      const sr = Number(s.SampleRate || 0);
      return { mix: ch, sr: sr ? String(sr / 1000).replace('.', this.uiLang === 'cs' ? ',' : '.') : '', br: kb ? String(kb) : this.t('ed_aud_br_variable') };
    },
    edFmtBytes(b) {
      const n = Number(b || 0);
      if (n >= 1073741824) return (n / 1073741824).toFixed(1).replace('.', this.uiLang === 'cs' ? ',' : '.') + ' GB';
      return Math.max(1, Math.round(n / 1048576)) + ' MB';
    },
    // --- titulky
    edSubSrcLabel(s) {
      if (!s) return '';
      if (s.IsFakeForeignAudioScanTrack) return this.t('ed_sub_fas');
      return `${s.TrackNumber}: ${s.Language || s.LanguageCode || ''}` + (s.Name ? ` – ${s.Name}` : '') + this.edSubSrcForced(s);
    },
    // Titulky s příznakem „vynucené“ ve zdroji (2.16.0-dev.25) – když to neříká už název stopy
    edSubSrcForced(st) {
      const f = ((this.edSti.HBC || {}).SubForced || []).includes(Number((st || {}).TrackNumber)) && !/forced|vynucen/i.test(st.Name || '');
      return f ? ' · ' + this.t('prep_sub_forced') : '';
    },
    edSubLabel(tr) {
      const st = tr.SourceTrack || {};
      if (tr.IsSrtSubtitle) return this.t('ed_sub_file', (tr.SrtPath || '').split(/[\\/]/).pop(), st.LanguageCode || 'und');
      return this.edSubSrcLabel(st);
    },
    edSubAdd(v) {
      if (v === '' || v == null) return;
      const list = this.ed.task.SubtitleTracks || (this.ed.task.SubtitleTracks = []);
      if (v === 'fas') list.push({ SourceTrack: { IsFakeForeignAudioScanTrack: true, TrackNumber: 0 }, Forced: true, Burned: false, Default: false });
      else list.push({ SourceTrack: { TrackNumber: Number(v) }, Forced: false, Burned: false, Default: false });
      this.edChanged('');
    },
    // Přidání víc stop najednou a výběr znovu podle pravidel – jako nabídka Tracks a Reload v HandBrake GUI (2.16.0-dev.27).
    // kind 'audio' | 'subs', what 'all' | 'langs' (jazyky z Nastavení → Příprava) | 'cc' (skryté titulky)
    edLeft(kind, what = 'all') {
      const a = kind === 'audio', t = this.ed.task || {};
      const used = a ? (t.AudioTracks || []).map(x => this.edAudioTn(x)) : (t.SubtitleTracks || []).filter(x => !x.IsSrtSubtitle).map(x => Number((x.SourceTrack || {}).TrackNumber));
      const langs = ((this.state.settings || {}).prep_track_rules || {}).langs || [];
      const menu = a ? this.edAudioMenu().map(x => x.tn) : null;
      return ((a ? this.edSti.AudioTracks : this.edSti.Subtitles) || []).filter(s => {
        const n = Number(s.TrackNumber), lc = String(s.LanguageCode || s.LanguageCodeClean || 'und').toLowerCase();
        return !used.includes(n) && (!menu || menu.includes(n))
          && (what !== 'langs' || langs.includes(['nob', 'nno'].includes(lc) ? 'nor' : lc)) && (what !== 'cc' || /^(CC|EIA)/i.test(s.TypeString || ''));
      });
    },
    edAddLeft(kind, what = 'all') {
      for (const s of this.edLeft(kind, what)) {
        const tn = Number(s.TrackNumber);
        if (kind === 'audio') {
          this.ed.task.AudioTracks.push({ ScannedTrack: { TrackNumber: tn }, Encoder: { ShortName: 'copy', IsPassthru: true }, MixDown: '', Bitrate: 0,
            SampleRate: 0, EncoderRateType: 0, Quality: null, Gain: 0, DRC: 0, TrackName: s.Name || '' });
        } else this.ed.task.SubtitleTracks.push({ SourceTrack: { TrackNumber: tn }, Forced: false, Burned: false, Default: false, Name: s.Name || '' });
      }
      this.edChanged('');
    },
    edSrtAdd(path) {
      const f = ((this.ed.m && this.ed.m.srt_files) || []).find(x => x.path === path);
      if (!f) return;
      const list = this.ed.task.SubtitleTracks || (this.ed.task.SubtitleTracks = []);
      // kódování podle odhadu Manageru (české titulky bývají ve Windows-1250) – v řádku stopy jde změnit (2.16.0-dev.15, GUI-2.2.2a)
      list.push({ IsSrtSubtitle: true, SrtPath: f.path, SrtLangCode: f.lang || 'und', SrtCharCode: f.charset || 'UTF-8', SrtOffset: 0, Forced: false, Burned: false, Default: false, SourceTrack: {} });
      this.ed.srtSel = '';
      this.edChanged('');
    },
    edSubFlag(tr, flag) {
      // výchozí i vypálená smí být jen jedna stopa (jako HandBrake)
      const v = !tr[flag];
      if (v && (flag === 'Default' || flag === 'Burned')) (this.ed.task.SubtitleTracks || []).forEach(x => { x[flag] = false; });
      tr[flag] = v;
      this.edChanged('');
    },
    // --- příkaz a uložení jako preset
    edCliText() {
      const q = s => (/^[A-Za-z0-9_\-.,:=/+@%]+$/.test(s) ? s : `"${String(s).replace(/(["\\$`])/g, '\\$1')}"`);
      return ((this.ed.m && this.ed.m.cli) || []).map(q).join(' ');
    },
    async edCopyCli() {
      const txt = this.edCliText();
      let ok = false;
      try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(txt); ok = true; } } catch (e) { ok = false; }
      if (!ok) {
        // http:// v LAN nemá clipboard API → záložní kopírování přes skryté pole
        try {
          const ta = document.createElement('textarea');
          ta.value = txt; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
          document.body.appendChild(ta); ta.select(); ok = document.execCommand('copy'); document.body.removeChild(ta);
        } catch (e) { ok = false; }
      }
      if (ok) { this.ed.cliCopied = true; setTimeout(() => { this.ed.cliCopied = false; }, 1500); }
      else this.toast(this.t('ed_cli_copy_failed'), 'warn');
    },
    edOpenSavePreset() {
      const p = this.ed.m?.preset || {};
      Object.assign(this.ed.save, { open: true, busy: false, replace: false,
        name: p.kind === 'user' ? p.name : ((p.name || this.t('ed_preset_new_name')) + ' ' + this.t('ed_preset_copy_suffix')), desc: '' });
    },
    async edSavePreset() {
      const ed = this.ed, sv = ed.save;
      const name = String(sv.name || '').trim();
      if (!name || sv.busy) return;
      sv.busy = true;
      await this.edFlush();
      const cur = ed.m?.preset || {};
      const body = { name, task: ed.task, base_key: ed.presetKey, description: sv.desc || '' };
      if (sv.replace && cur.kind === 'user') body.replace_key = cur.key;
      const res = await this.edPost('/api/v2/presets/save', body, 60000);
      sv.busy = false;
      if (!res.ok) { this.toast(this.edErrText(res.d.error || res.d.detail), 'error'); return; }
      sv.open = false;
      this.toast(this.t('toast_pp_saved', res.d.name), 'success');
      await this.presetsLoad();
      // úloha teď odpovídá uloženému presetu (už není „upravená“); nic se nepřestavuje
      ed.presetKey = res.d.key;
      if (ed.mode === 'draft') {
        const r2 = await this.edPost(`/api/v2/prep/draft/${ed.id}/update`, { task: ed.task, out_name: ed.outName, dts_mode: ed.dtsMode, preset_key: res.d.key });
        if (r2.ok) this.edApply(r2.d);
      } else {
        this.edChanged('');
      }
    },
    edPresetLabel(p) {
      if (!p) return '';
      return p.name + (p.loaded === false ? ' …' : '');
    },
    // ---------------------------------------------------------------- PRESETY (okno Presety)
    ppOpen() {
      this.pp.open = true;
      this.pp.result = null;
      this.pp.confirm = '';
      this.pushModalHistory();
      this.presetsLoad();
    },
    async ppImport(ev) {
      const f = ev && ev.target && ev.target.files && ev.target.files[0];
      if (ev && ev.target) ev.target.value = '';
      if (!f || this.pp.importing) return;
      this.pp.importing = true;
      this.pp.result = null;
      const fd = new FormData();
      fd.append('file', f, f.name);
      const r = await this.apiFetch('/api/v2/presets/import' + (this.pp.replace ? '?replace=true' : ''), { method: 'POST', body: fd }, 120000);
      const d = await r.json().catch(() => ({}));
      this.pp.importing = false;
      if (!r.ok || !d.ok) { this.toast(this.t('toast_pp_import_failed', this.edErrText(d.error || d.detail)), 'error'); return; }
      this.pp.result = d;
      await this.presetsLoad();
    },
    async ppExport(keys) {
      const list = (keys || []).filter(Boolean);
      if (!list.length) return;
      const r = await this.apiFetch('/api/v2/presets/export', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ keys: list }) }, 60000);
      if (!r.ok) { this.toast(this.t('toast_prep_failed'), 'error'); return; }
      const blob = await r.blob();
      const cd = r.headers.get('content-disposition') || '';
      const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
      const name = m ? decodeURIComponent(m[1]) : 'presets.json';
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = name;
      document.body.appendChild(a);
      a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    },
    ppStartRename(p) { this.pp.renameKey = p.key; this.pp.renameVal = p.name; },
    async ppRename() {
      const key = this.pp.renameKey, name = String(this.pp.renameVal || '').trim();
      if (!key || !name) { this.pp.renameKey = ''; return; }
      const res = await this.edPost('/api/v2/presets/rename', { key, name });
      if (!res.ok) { this.toast(this.edErrText(res.d.error || res.d.detail), 'error'); return; }
      this.pp.renameKey = '';
      await this.presetsLoad();
    },
    async ppDelete(p) {
      // nevratné → dvojí kliknutí
      if (this.pp.confirm !== 'del:' + p.key) {
        this.pp.confirm = 'del:' + p.key;
        clearTimeout(this._ppConfirmTimer);
        this._ppConfirmTimer = setTimeout(() => { this.pp.confirm = ''; }, 4000);
        return;
      }
      this.pp.confirm = '';
      const res = await this.edPost('/api/v2/presets/delete', { key: p.key });
      if (!res.ok) { this.toast(this.edErrText(res.d.error || res.d.detail), 'error'); return; }
      this.pp.sel = this.pp.sel.filter(k => k !== p.key);
      this.toast(this.t('toast_pp_deleted', p.name), 'info');
      await this.presetsLoad();
    },
    async ppSetDefault(v) {
      const d = await this.prepPost('/api/v2/prep/settings', { default_preset: String(v || 'auto') });
      if (d) {
        this.presets.def = d.default_preset || 'auto';
        if (this.state.settings) this.state.settings.prep_default_preset = this.presets.def;   // Nastavení → Nové úlohy
        this._settingsSnapMerge({ prep_default_preset: this.presets.def });
      }
    },
    async ppSetInterlace(on) {
      const d = await this.prepPost('/api/v2/prep/settings', { interlace_auto: Boolean(on) });
      if (d) {
        this.presets.interlaceAuto = Boolean(d.interlace_auto);
        if (this.state.settings) this.state.settings.prep_interlace_auto = this.presets.interlaceAuto;   // profil v Nastavení
        this._settingsSnapMerge({ prep_interlace_auto: this.presets.interlaceAuto });
      }
    },
    // Filtr pro prokládaný zdroj (Nastavení → Příprava, 2.16.0-dev.15): ukládá se hned jako přepínač nad ním
    deintCfg() {
      const s = this.state.settings || {};
      return { filter: s.prep_deint_filter || 'bwdif', preset: s.prep_deint_preset || 'default', comb: s.prep_comb_detect || 'default' };
    },
    deintPresetOpts(filter) {
      const lab = { default: this.t('ed_default'), bob: 'Bob', 'skip-spatial': this.t('set_deint_skip_spatial'), eedi2: 'EEDI2', eedi2bob: 'EEDI2 Bob' };
      const keys = { bwdif: ['default', 'bob'], yadif: ['default', 'skip-spatial', 'bob'], decomb: ['default', 'bob', 'eedi2', 'eedi2bob'] }[filter] || ['default'];
      return keys.map(k => ({ k, label: lab[k] || k }));
    },
    deintName(filter) { return { bwdif: 'Bwdif', yadif: 'Yadif', decomb: 'Decomb' }[filter] || 'Bwdif'; },
    async ppSetDeint(field, value) {
      const body = { [field]: String(value || '') };
      const d = await this.prepPost('/api/v2/prep/settings', body);
      if (d && d.deint && this.state.settings) {
        const vals = { prep_deint_filter: d.deint.filter, prep_deint_preset: d.deint.preset, prep_comb_detect: d.deint.comb };
        Object.assign(this.state.settings, vals);
        this._settingsSnapMerge(vals);
      }
    },
    _settingsSnapMerge(vals) {
      // hodnota uložená hned (mimo tlačítko Uložit): zapsat i do snímku Nastavení, ať ji „Zahodit“ nevrátí
      // (2.16.0-dev.15, GUI-3.2.3)
      if (!this.settingsSnapshot) return;
      try {
        const snap = JSON.parse(this.settingsSnapshot) || {};
        Object.assign(snap, vals || {});
        this.settingsSnapshot = JSON.stringify(snap);
      } catch (e) { /* snímek nečitelný – nic */ }
    },
    ppKindLabel(p) { return this.t(p.kind === 'hbc' ? 'pp_kind_hbc' : (p.kind === 'user' ? 'pp_kind_user' : 'pp_kind_hb')); },
    ppQualityText(p) {
      if (p.rf != null) return 'RF ' + String(p.rf).replace('.', this.uiLang === 'cs' ? ',' : '.');
      return p.bitrate ? (p.bitrate + ' kb/s') : '';
    },
    prepDraftOf(row) { return (row && (this.prep.drafts || {})[row.id]) || null; },
    ppDesc(p) {
      // popis presetu v jazyce webu (presety HB Clusteru mají text v locales), jinak popis z presetu
      if (!p) return '';
      if (p.desc_key) { const s = this.t(p.desc_key); if (s !== p.desc_key) return s; }
      return p.desc || '';
    },
    ppWarnText(w) {
      const str = String(w || '');
      const i = str.indexOf(':');
      if (i < 0) return str;
      const k = 'pp_warn_' + str.slice(0, i);
      const s = this.t(k, str.slice(i + 1));
      return s === k ? str : s;
    },
    switchTab(t, settingsSec = null, preserveSearch = false) {
      {
        // krátká animace loga podle záložky: fronta/dokončené/hledání = pulz středu, workery/monitoring = rohy,
        // živé logy = tečky z rohů do středu (logy tečou od workerů k Manageru), nastavení = postupně se rozsvítí nožičky čipu
        const fx = { queue: 'hub', prep: 'hub', history: 'hub', search: 'hub', workers: 'nodes', monitoring: 'nodes', logs: 'flow', settings: 'pins', changelog: 'pins', import: 'hub' }[t];
        if (fx && this.activeTab !== t) this.playLogoFx(fx);
      }
      if (t === 'changelog') { t = 'settings'; settingsSec = 'changelog'; }
      if (t === 'import') { t = 'queue'; }
      if (t === 'workers' && (this.state.workers || []).length === 0) {
        // žádný worker: „+“ Přidat worker jemně zapulzuje
        this.pulseAddWorkerBtn = true;
        clearTimeout(this._pulseAddWorkerTimer);
        this._pulseAddWorkerTimer = setTimeout(() => { this.pulseAddWorkerBtn = false; }, 6000);
      }
      this.closeMoreActions();
      const prevTab = this.activeTab;
      // odchod z Nastavení s neuloženými změnami: lišta Uložit / Zahodit je jen v Nastavení – připomenout (2.16.0-dev.15, P27)
      if (prevTab === 'settings' && t !== 'settings') {
        if (this.settingsDirty) this.toast(this.t('toast_settings_unsaved_left'), 'warn');
        else if (this.secNetDirty) this.toast(this.t('toast_sec_net_unsaved'), 'warn');
      }
      if (prevTab === 'queue' && !['queue', 'search', 'history'].includes(t) && !preserveSearch && !this.hasPanelFilterCriteria) {
        this.queueFiltersExpanded = false;
      }
      this.activeTab = t;
      if (t === 'settings') this.mobileSetList = !settingsSec;   // mobil: bez konkrétní sekce → seznam sekcí
      if (t === 'settings' && settingsSec) this.setSettingsSection(settingsSec);
      if (t === 'search') {
        this.searchInQueue = true;
        this.searchInCompleted = true;
        if (!this.prep.loaded) this.prepFetch(true);
        this.resetFilterPages();
        if (this.histPart()) {
          this.fetchHistory().then(() => this.$nextTick(() => this.pruneUnavailableFilters()));
        } else {
          this.$nextTick(() => this.pruneUnavailableFilters());
        }
        this.$nextTick(() => this.initSortable());
        this.focusUnifiedSearch();
      }
      if (t === 'history') {
        this.searchInCompleted = true;
        this.searchInQueue = false;
        this.resetFilterPages();
        this.fetchHistory().then(() => this.$nextTick(() => this.pruneUnavailableFilters()));
        this.$nextTick(() => this.pruneUnavailableFilters());
      }
      if (t === 'changelog') this.fetchChangelog();
      if (t === 'logs') { this.fetchLogs(); this.fetchLogHistory(); }
      if (t === 'prep') this.prepFetch(true).then(() => this.prepSchedule());
      if (t === 'queue') {
        this.searchInQueue = true;
        this.searchInCompleted = false;
        if (prevTab !== 'queue') {
          if (preserveSearch || this.hasPanelFilterCriteria) {
            this.queueFiltersExpanded = true;
          } else if (prevTab === 'search' || prevTab === 'history') {
            this.queueFiltersExpanded = false;
          }
        }
        this.$nextTick(() => {
          this.pruneUnavailableFilters();
          this.initSortable();
        });
      }
      this.$nextTick(() => this.syncPulseAnimations());
      this.pushNavHistory();
    },
    parseNavHash() {
      if (typeof window === 'undefined') return null;
      const raw = String(window.location.hash || '').replace(/^#\/?/, '').trim();
      if (!raw) return null;
      const [head, sub] = raw.split('/');
      const validTabs = ['queue', 'prep', 'history', 'search', 'workers', 'monitoring', 'logs', 'settings'];
      if (!validTabs.includes(head)) return null;
      if (head === 'settings') {
        if (sub && SETTINGS_SECTIONS.includes(sub)) {
          return { tab: 'settings', section: sub, mobileSetList: false };
        }
        return { tab: 'settings', section: this.state?.settingsSection || 'general', mobileSetList: true };
      }
      return { tab: head, section: this.state?.settingsSection || 'general', mobileSetList: true };
    },
    pushNavHistory(replace = false) {
      if (typeof window === 'undefined' || !window.history || this._applyingPopState) return;
      const st = {
        hbNav: true,
        tab: this.activeTab || 'queue',
        section: this.state?.settingsSection || 'general',
        mobileSetList: Boolean(this.mobileSetList)
      };
      const cur = window.history.state;
      if (!replace && cur && cur.hbNav && !cur.modal && cur.tab === st.tab && cur.section === st.section && Boolean(cur.mobileSetList) === st.mobileSetList) {
        return;
      }
      try {
        window.history[replace ? 'replaceState' : 'pushState'](st, '', this.navUrl());
      } catch (e) {}
    },
    // 2.17.0-dev.5: adresa v prohlížeči zůstává čistá (jen cesta, bez „?v=…“ a „#záložka“). Záložka je jen v historii
    // prohlížeče (Zpět, F5); odkaz „/#workers“ nebo „/#settings/security“ (okno Windows workeru, readme_images) ji dál otevře.
    navUrl() {
      return (typeof window !== 'undefined' && window.location && window.location.pathname) || '/';
    },
    navCleanUrl() {
      try {
        if (window.location.search || window.location.hash) window.history.replaceState(window.history.state, '', this.navUrl());
      } catch (e) {}
    },
    navFromHistory() {
      // Obnovení stránky (F5) nebo návrat z jiné stránky: záložka z uložené historie; nové otevření adresy = Fronta jako dřív.
      try {
        const nav = (window.performance && performance.getEntriesByType) ? performance.getEntriesByType('navigation')[0] : null;
        if (!nav || (nav.type !== 'reload' && nav.type !== 'back_forward')) return null;
        const st = window.history.state;
        const validTabs = ['queue', 'prep', 'history', 'search', 'workers', 'monitoring', 'logs', 'settings'];
        if (!st || !st.hbNav || !validTabs.includes(st.tab)) return null;
        const section = SETTINGS_SECTIONS.includes(st.section) ? st.section : 'general';
        return { tab: st.tab, section, mobileSetList: Boolean(st.mobileSetList) };
      } catch (e) {
        return null;
      }
    },
    navApply(st) {
      this._applyingPopState = true;
      try {
        if (st.tab === 'settings') {
          this.switchTab('settings', st.mobileSetList ? null : (st.section || 'general'));
          this.mobileSetList = Boolean(st.mobileSetList);
        } else {
          this.switchTab(st.tab || 'queue');
        }
      } finally {
        this._applyingPopState = false;
      }
    },
    onHashChange() {
      // Odkaz s „#…“ na už otevřené stránce (popstate ho obvykle zpracuje dřív a adresu vyčistí – pak tu není co dělat).
      if (typeof window === 'undefined' || !window.location.hash) return;
      const st = this.parseNavHash();
      if (st) this.navApply(st);
      this.pushNavHistory(true);
    },
    pushModalHistory() {
      if (typeof window === 'undefined' || !window.history || this._applyingPopState) return;
      const cur = window.history.state;
      if (cur && cur.hbNav && cur.modal) return;
      const st = {
        hbNav: true,
        modal: true,
        tab: this.activeTab || 'queue',
        section: this.state?.settingsSection || 'general',
        mobileSetList: Boolean(this.mobileSetList)
      };
      try {
        window.history.pushState(st, '', this.navUrl());
      } catch (e) {}
    },
    onPopState(ev) {
      // Gesto / tlačítko Zpět na mobilu i desktopu: nejdřív zavřít otevřené okno/nabídku, pak vrátit předchozí záložku nebo sekci Nastavení.
      if (this.sample.open) { this.sampleClose(); this.pushModalHistory(); return; }                 // okna nad editorem nebo detailem zdroje
      if (this.sizeW.open) { this.sizeClose(); this.pushModalHistory(); return; }
      if (this.ed?.open && this.ed.fr.full) { this.edFullClose(); this.pushModalHistory(); return; }
      if (this.ed?.open) { if (this.ed.closeAsk) { this.ed.closeAsk = false; this.pushModalHistory(); return; } this.edClose(); return; }
      if (this.me?.open) { this.meClose(); return; }
      if (this.again?.open) { this.againClose(); return; }
      if (this.ppx?.open) { this.ppx.open = false; return; }
      if (this.pp?.open) { this.pp.open = false; return; }
      if (this.prepPicker?.open) { this.prepPicker.open = false; return; }
      if (this.prepDetail?.open) { this.prepDetail.open = false; return; }
      if (this.smbModal?.open) { this.smbModal.open = false; this.confirmingClearSmb = false; return; }
      if (this.addWorkerModal?.open) { this.addWorkerModal.open = false; return; }
      if (this.dupModal?.open) { this.dupModal.open = false; return; }
      if (this.inspectModal?.open) { this.inspectModal.open = false; return; }
      if (this.moreActionsOpen) { this.closeMoreActions(); return; }
      if (this.mobileMoreOpen) { this.mobileMoreOpen = false; return; }

      const fromState = Boolean(ev && ev.state && ev.state.hbNav);
      const st = fromState ? ev.state : this.parseNavHash();
      if (!st) { this.navCleanUrl(); return; }
      this.navApply(st);
      if (!fromState) this.pushNavHistory(true);   // přišlo z „#…“ v adrese – záložku uložit do historie, adresu vyčistit
    },
    // ---------------------------------------------------------------- ZABEZPEČENÍ (krok 1: přihlášení do webu)
    _secErrMsg(d) {
      const det = d && d.detail;
      if (det === 'password_too_short') return this.t('toast_sec_pw_short');
      if (det === 'bad_password') return this.t('toast_sec_bad_pw');
      if (det === 'too_many_attempts') return this.t('toast_sec_wait', d.retry_after || 60);
      return this.t('toast_sec_failed');
    },
    async securityRefreshSession() {
      const r = await this.apiFetch('/api/auth/status', { cache: 'no-store' });
      if (r.ok) { const d = await r.json().catch(() => ({})); this.secHasSession = !!d.session; }
    },
    _secNetNorm(n) {
      const split = (txt) => String(txt || '').split(/[\s,;]+/).map(x => x.trim()).filter(Boolean).join(',');
      return JSON.stringify([!!n.home_bypass, split(n.networksText), !!n.behind_proxy, split(n.proxiesText), !!n.trust_cf_header, !!n.public_stats]);
    },
    _secNetFromInfo() {
      const s = this.secInfo || {};
      return {
        home_bypass: !!s.home_bypass,
        networksText: (s.home_networks || []).join('\n'),
        behind_proxy: !!s.behind_proxy,
        proxiesText: (s.trusted_proxies || []).join('\n'),
        trust_cf_header: !!s.trust_cf_header,
        public_stats: s.public_stats !== false
      };
    },
    secNetReset() { this.secNet = this._secNetFromInfo(); this.secNetBase = this._secNetNorm(this.secNet); },
    securityOpen(force = false) {
      if (!this.stateLoaded) return;   // počkat na první fetchState(), aby se secNet/secDevices/secPk nevyplnily prázdnými výchozími hodnotami
      const s = this.secInfo;
      // Rozepsané a neuložené „Síť a přístup“ se při návratu do sekce nepřepíší (2.16.0-dev.15, P27)
      if (force || !this.secNetDirty) {
        this.secNet = this._secNetFromInfo();
        this.secNetBase = this._secNetNorm(this.secNet);
      }
      this.secForm = { ...this.secForm, new1: '', new2: '', cur: '', disablePw: '' };
      this.securityRefreshSession();
      if (s.enabled) { this.securityLoadDevices(); this.secPasskeysLoad(); }
    },
    async secNameAct(action, name) {
      // název, pod kterým se web otevře bez hesla: povolit | nepovolovat | není můj
      const r = await this.apiFetch('/api/v2/security/names', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action, name }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) { this.toast(d.detail === 'bad_name' ? this.t('toast_sec_bad_name') : this._secErrMsg(d), 'warn'); return; }
      this._secApply(d);
      if (action === 'allow') { this.secForm.name = ''; this.toast(this.t('toast_sec_saved')); }
    },
    _secApply(d) {
      if (d && d.security) this.state.security = { ...(this.state.security || {}), ...d.security };
    },
    async securityEnable() {
      const f = this.secForm;
      if ((f.new1 || '').length < 8) { this.toast(this.t('toast_sec_pw_short'), 'warn'); return false; }
      if (f.new1 !== f.new2) { this.toast(this.t('toast_sec_pw_mismatch'), 'warn'); return false; }
      f.busy = true;
      const r = await this.apiFetch('/api/v2/security/enable', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password: f.new1, remember: !!f.remember }) });
      const d = await r.json().catch(() => ({}));
      f.busy = false;
      if (!r.ok) { this.toast(this._secErrMsg(d), 'error'); return false; }
      this._secApply(d);
      this.secForm = { ...this.secForm, new1: '', new2: '' };
      this.secHasSession = true;
      this.toast(this.t('toast_sec_enabled'));
      this.securityLoadDevices();
      if (this.showOnboardingModal) this.ensureDlToken(true);
      return true;
    },
    async securityChangePassword() {
      const f = this.secForm;
      if ((f.new1 || '').length < 8) { this.toast(this.t('toast_sec_pw_short'), 'warn'); return; }
      if (f.new1 !== f.new2) { this.toast(this.t('toast_sec_pw_mismatch'), 'warn'); return; }
      f.busy = true;
      const r = await this.apiFetch('/api/v2/security/password', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ current: f.cur, new: f.new1, logout_others: !!f.logoutOthers }) });
      const d = await r.json().catch(() => ({}));
      f.busy = false;
      if (!r.ok) { this.toast(this._secErrMsg(d), 'error'); return; }
      this._secApply(d);
      this.secForm = { ...this.secForm, cur: '', new1: '', new2: '' };
      this.toast(this.t('toast_sec_pw_changed'));
      this.securityLoadDevices();
    },
    _secWkApply(d) {
      if (d && d.workers) this.state.security = { ...(this.state.security || {}), workers: d.workers };
    },
    secWkStatusLabel(r) {
      if (r.status === 'approved') return '✓ ' + this.t('sec_wk_st_approved');
      if (r.status === 'known') return '✓ ' + this.t('sec_wk_has_key');
      if (r.status === 'rejected') return this.t('sec_wk_st_rejected', this.formatEpoch(r.until));
      if (r.status === 'ignored') return this.t('sec_wk_st_ignored');
      return r.status;
    },
    async secAutoWindow(on) {
      const r = await this.apiFetch('/api/v2/security/workers/auto', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled: !!on }) });
      const d = await r.json().catch(() => ({}));
      if (r.ok) this._secWkApply(d);
    },
    async secWorkerAct(r, action) {
      if ((action === 'reject' || action === 'ignore') && !this.secConfirmed((action === 'reject' ? 'rej_' : 'ign_') + r.id)) return;
      const res = await this.apiFetch(`/api/v2/security/workers/${encodeURIComponent(r.id)}/${action}`, { method: 'POST' });
      const d = await res.json().catch(() => ({}));
      if (!res.ok || !d.ok) { this.toast(this.t('toast_sec_failed'), 'error'); return; }
      this._secWkApply(d);
      this.toast(this.t('toast_sec_wk_' + (d.action || action), r.name));
    },
    async ensureDlToken(force = false) {
      // jednorázový odkaz (1 h) pro stažení Windows balíčku; se zaškrtnutým předschválením se worker schválí sám
      const m = this.addWorkerModal;
      if (!force && m.dlToken && (m.dlExp * 1000 - Date.now()) > 10 * 60000) return;
      const r = await this.apiFetch('/api/v2/security/join_token', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ join: !!m.preapprove }) });
      const d = await r.json().catch(() => ({}));
      if (r.ok && d.token) { m.dlToken = d.token; m.dlExp = d.expires || 0; }
    },
    secScrollTo(refName) {
      this.$nextTick(() => {
        const el = this.$refs[refName];
        if (el && el.scrollIntoView) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    },
    _b2a(s) { s = String(s || '').replace(/-/g, '+').replace(/_/g, '/'); while (s.length % 4) s += '='; const bin = atob(s); const u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i); return u.buffer; },
    _a2b(buf) { const u = new Uint8Array(buf); let s = ''; for (let i = 0; i < u.length; i++) s += String.fromCharCode(u[i]); return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); },
    async secPasskeysLoad() {
      const r = await this.apiFetch('/api/v2/security/passkeys', { cache: 'no-store' });
      if (r.ok) { const d = await r.json().catch(() => ({})); this.secPk = { usable: !!d.usable, https: !!d.https, lib: d.lib !== false, rp_id: d.rp_id || '', items: d.items || [] }; }
    },
    async secPasskeyAdd() {
      if (!window.PublicKeyCredential || !window.isSecureContext) { this.toast(this.t('sec_pk_need_https'), 'warn'); return; }
      this.secForm.busy = true;
      try {
        const r = await this.apiFetch('/api/v2/security/passkeys/register/options', { method: 'POST' });
        const o = await r.json().catch(() => ({}));
        if (!r.ok || !o.options) throw new Error('options');
        const pk = o.options;
        pk.challenge = this._b2a(pk.challenge);
        pk.user.id = this._b2a(pk.user.id);
        (pk.excludeCredentials || []).forEach(c => { c.id = this._b2a(c.id); });
        const cr = await navigator.credentials.create({ publicKey: pk });
        const body = { challenge_id: o.challenge_id, name: this.uaLabel(navigator.userAgent), credential: {
          id: cr.id, rawId: this._a2b(cr.rawId), type: cr.type, clientExtensionResults: {},
          response: { clientDataJSON: this._a2b(cr.response.clientDataJSON), attestationObject: this._a2b(cr.response.attestationObject),
                      transports: (cr.response.getTransports ? cr.response.getTransports() : []) } } };
        const v = await this.apiFetch('/api/v2/security/passkeys/register/verify', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        if (!v.ok) throw new Error('verify');
        this.toast(this.t('toast_sec_pk_added'));
        this.secPasskeysLoad();
      } catch (e) {
        if (e && e.name === 'InvalidStateError') {
          this.toast(this.t('toast_sec_pk_exists'), 'warn');
        } else {
          this.toast(this.t('toast_sec_pk_failed'), 'warn');
        }
      } finally {
        this.secForm.busy = false;
      }
    },
    async secPasskeyRemove(p) {
      if (!this.secConfirmed('pk_' + p.id)) return;
      const r = await this.apiFetch('/api/v2/security/passkeys/' + encodeURIComponent(p.id), { method: 'DELETE' });
      if (r.ok) { this.toast(this.t('toast_sec_pk_removed')); this.secPasskeysLoad(); }
    },
    secUseProxyIp() {
      // „Použít {IP}“: adresu přidat do seznamu proxy, ostatní ponechat (2.16.0-dev.15, P27 – dřív seznam přepsala)
      const ip = String(this.secInfo.peer_ip || '').trim();
      this.secNet.behind_proxy = true;
      if (!ip) return;
      const list = String(this.secNet.proxiesText || '').split(/[\s,;]+/).map(x => x.trim()).filter(Boolean);
      if (!list.includes(ip)) list.push(ip);
      this.secNet.proxiesText = list.join('\n');
    },
    secToggleProxy() {
      // zapnutí „Používám reverse proxy“: prázdné pole předvyplnit adresou proxy, kterou Manager právě vidí
      this.secNet.behind_proxy = !this.secNet.behind_proxy;
      if (this.secNet.behind_proxy && !String(this.secNet.proxiesText || '').trim() && this.secInfo.proxy_hint && this.secInfo.peer_ip) {
        this.secNet.proxiesText = this.secInfo.peer_ip;
      }
    },
    secConfirmed(key) {
      // 1. klik = „Opravdu …?“ (4 s), 2. klik = provést
      clearTimeout(this._secConfirmTimer);
      if (this.secConfirm === key) { this.secConfirm = ''; return true; }
      this.secConfirm = key;
      this._secConfirmTimer = setTimeout(() => { this.secConfirm = ''; }, 4000);
      return false;
    },
    async securityDisable() {
      const f = this.secForm;
      if (!f.disablePw) { this.toast(this.t('toast_sec_bad_pw'), 'warn'); return; }
      if (!this.secConfirmed('disable')) return;
      f.busy = true;
      const r = await this.apiFetch('/api/v2/security/disable', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password: f.disablePw }) });
      const d = await r.json().catch(() => ({}));
      f.busy = false;
      if (!r.ok) { this.toast(this._secErrMsg(d), 'error'); return; }
      this._secApply(d);
      this.secForm = { ...this.secForm, disablePw: '' };
      this.secDevices = [];
      this.secHasSession = false;
      this.toast(this.t('toast_sec_disabled'));
    },
    async securitySaveNetwork() {
      const split = (txt) => String(txt || '').split(/[\s,;]+/).map(x => x.trim()).filter(Boolean);
      const n = this.secNet;
      const body = this.secInfo.addresses_masked
        ? { public_stats: !!n.public_stats }
        : {
            home_bypass: !!n.home_bypass, home_networks: split(n.networksText),
            behind_proxy: !!n.behind_proxy, trusted_proxies: split(n.proxiesText),
            trust_cf_header: !!n.trust_cf_header, public_stats: !!n.public_stats
          };
      this.secForm.busy = true;
      const r = await this.apiFetch('/api/v2/security/network', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      const d = await r.json().catch(() => ({}));
      this.secForm.busy = false;
      if (!r.ok) { this.toast(this._secErrMsg(d), 'error'); return; }
      this._secApply(d);
      this.securityOpen(true);
      this.toast(this.t('toast_sec_saved'));
    },
    async securityLoadDevices() {
      const r = await this.apiFetch('/api/v2/security/devices', { cache: 'no-store' });
      if (r.ok) { const d = await r.json().catch(() => ({})); this.secDevices = d.devices || []; }
    },
    async securityRemoveDevice(id) {
      if (!this.secConfirmed('dev_' + id)) return;
      const r = await this.apiFetch('/api/v2/security/devices/' + encodeURIComponent(id), { method: 'DELETE' });
      if (r.ok) { this.toast(this.t('toast_sec_device_removed')); this.securityLoadDevices(); }
    },
    async securityLogoutOthers() {
      if (!this.secConfirmed('others')) return;
      const r = await this.apiFetch('/api/v2/security/devices/logout_others', { method: 'POST' });
      if (r.ok) { this.toast(this.t('toast_sec_device_removed')); this.securityLoadDevices(); }
    },
    async logoutWeb() {
      await this.apiFetch('/api/auth/logout', { method: 'POST' });
      window.location.href = '/login';
    },
    uaLabel(ua) {
      const s = String(ua || '');
      const os = /Android/i.test(s) ? 'Android' : /iPhone/i.test(s) ? 'iPhone' : /iPad/i.test(s) ? 'iPad' : /Windows/i.test(s) ? 'Windows'
        : /Mac OS X|Macintosh/i.test(s) ? 'macOS' : /CrOS/i.test(s) ? 'ChromeOS' : /Linux/i.test(s) ? 'Linux' : '';
      const br = /Edg\//.test(s) ? 'Edge' : /OPR\//.test(s) ? 'Opera' : /Firefox\//.test(s) ? 'Firefox' : /SamsungBrowser/.test(s) ? 'Samsung Internet'
        : /Chrome\//.test(s) ? 'Chrome' : /Safari\//.test(s) ? 'Safari' : '';
      return [br, os].filter(Boolean).join(' · ') || this.t('sec_device_unknown');
    },
    formatEpoch(sec) {
      if (!sec) return '-';
      try { return new Date(sec * 1000).toLocaleString(this.uiLang === 'cs' ? 'cs-CZ' : 'en-GB', { day: 'numeric', month: 'numeric', hour: '2-digit', minute: '2-digit' }); } catch (e) { return '-'; }
    },
    mobileSettingsBack() {
      this.mobileSetList = true;
      window.scrollTo({ top: 0 });
      this.pushNavHistory();
    },
    helpOn(k) { return this.helpDetailed || Boolean(this.helpOpen[k]); },
    helpToggle(k) { this.helpOpen[k] = !this.helpOpen[k]; },
    setAdvToggle() {
      const on = !this.setAdv;
      this.setAdvPeek = false;
      this.setAdvPref = on;
      this.saveUiPref('set_advanced', on);
    },
    // Odkaz na volbu, která může být mezi rozšířenými: ukáže je jen teď (nastavení se nemění), najede k ní a zvýrazní ji
    setAdvGo(key) {
      if (!this.setAdv) this.setAdvPeek = true;
      this.$nextTick(() => setTimeout(() => {
        const el = document.querySelector(`[data-adv="${key}"]`);
        if (!el) return;
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        el.classList.add('is-flash');
        setTimeout(() => el.classList.remove('is-flash'), 1800);
      }, 60));
    },
    setSettingsSection(sec) {
      // „Historie změn“ je součástí sekce „O aplikaci“
      const toChangelog = (sec === 'changelog');
      if (toChangelog) sec = 'about';
      if (!this.state) this.state = {};
      const prevSec = this.state.settingsSection;
      this.state.settingsSection = SETTINGS_SECTIONS.includes(sec) ? sec : 'general';
      if (prevSec !== this.state.settingsSection) { this.setAdvPeek = false; this.helpOpen = {}; }
      if (prevSec === 'security' && this.state.settingsSection !== 'security' && this.secNetDirty) {
        this.toast(this.t('toast_sec_net_unsaved'), 'warn');
      }
      if (this.isMobileSettings && this.mobileSetList) {
        this.mobileSetList = false;
        if (!toChangelog) window.scrollTo({ top: 0 });
      }
      if (this.state.settingsSection === 'security') this.securityOpen();
      if (this.state.settingsSection === 'prep') {
        this.prepNamingPreviewLoad();
        if (!this.presets.loaded) this.presetsLoad();
        this.framesUsageLoad();          // mezipaměť náhledů (2.16.0-dev.7)
      }
      if (this.state.settingsSection === 'about') {
        this.markChangelogSeen();
        this.fetchChangelog();
        if (toChangelog) {
          this.$nextTick(() => setTimeout(() => {
            const el = this.$refs.aboutChangelog;
            if (el && el.scrollIntoView) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
          }, 60));
        }
      }
      if (this.activeTab === 'settings') this.pushNavHistory();
    },
    async fetchState(force = false) {
      if (!force && (this.isDragging || Date.now() < this.pausePollingUntil)) return;
      // skrytá záložka prohlížeče: stav jen 1× za 30 s (dřív každé 2 s i na pozadí), po návratu hned
      if (!force && document.hidden && Date.now() - (this._lastStateFetchAt || 0) < 30000) return;
      this._lastStateFetchAt = Date.now();
      if (this.isFetchingState) {
        if (force) this.pendingForcedFetch = true;
        return;
      }
      this.isFetchingState = true;
      this._stateAskAt = Date.now();
      const fetchSettingsSeq = this._settingsMutationSeq;
      const ctrl = this._stateCtrl = new AbortController();
      const tid = setTimeout(() => ctrl.abort(), 8000);
      try {
        const early = window.HB_STATE0;                     // první stav se stahuje už od začátku stránky (index.html, 2.20.0-dev.18)
        window.HB_STATE0 = null;
        let d = early ? await early : null;
        if (!d) {
          const r = await this.apiFetch('/api/v2/state', { cache: 'no-store', signal: ctrl.signal });
          if (r.ok) d = await r.json();
        }
        if (d) this.stateTake(d, fetchSettingsSeq);
      } catch (e) {
      } finally {
        clearTimeout(tid);
        this.isFetchingState = false;
        if (this.pendingForcedFetch) {
          this.pendingForcedFetch = false;
          this.fetchState(true);
        }
      }
    },
    // Nový stav z Manageru do stránky
    stateTake(d, fetchSettingsSeq = this._settingsMutationSeq) {
      // stránka už čeká na přenačtení kvůli nové verzi Manageru: stav nové verze nevykreslovat (2.16.0-dev.4) –
      // první sekundy po restartu Manageru (bez workerů) by jinak na chvíli ukázaly chybu ve staré stránce
      if (window._hbReloadingForVersion) return;
      const srvVer = String(d.version || d.manager_version || '').trim();
      if (srvVer) {
        if (!window._hbInitialVersion) {
          window._hbInitialVersion = srvVer;
        } else if (srvVer !== window._hbInitialVersion && !window._hbReloadingForVersion) {
          window._hbReloadingForVersion = true;
          (async () => {
            try {
              if (window.caches && typeof window.caches.keys === 'function') {
                const cacheNames = await window.caches.keys();
                await Promise.all(cacheNames.map(k => window.caches.delete(k)));
              }
            } catch (e) {}
            try {
              await fetch(window.location.href, { cache: 'reload', credentials: 'same-origin' });
            } catch (e) {}
            window.location.reload();
          })();
          return;
        }
      }
      if (!d.settings) d.settings = {};
      const curSec = this.state?.settingsSection || 'general';
      d.settingsSection = SETTINGS_SECTIONS.includes(curSec) ? curSec : 'general';  // jediný seznam sekcí (dřív zde zastaralý → skok na Obecné)
      const prevComp = this.state.analytics?.completed_count || 0;
      // Periodický polling NIKDY nepřepisuje rozpracovaná ani právě uložená nastavení
      // (ani při race condition mezi probíhajícím GETem a POST update_settings).
      if ((this.isSettingsEditLocked() || fetchSettingsSeq !== this._settingsMutationSeq) && this.state.settings) {
        d.settings = this.state.settings;
      } else {
        this.settingsSnapshot = JSON.stringify(d.settings);
      }
      // Nevracet rozpracovanou hodnotu max_slots, pokud uživatel právě píše do pole na kartě workeru.
      const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
      if (activeEl && activeEl.tagName === 'INPUT' && typeof activeEl.name === 'string' && activeEl.name.startsWith('slots_') && Array.isArray(d.workers)) {
        const focusedWorker = activeEl.name.slice(6);
        const prevW = (this.state?.workers || []).find(w => w.worker_name === focusedWorker);
        const nextW = d.workers.find(w => w.worker_name === focusedWorker);
        if (prevW && nextW) nextW.max_slots = prevW.max_slots;
      }
      this._stateAt = Date.now();                // kdy a po kolikáté přišel stav (průběh po návratu na stránku)
      this._stateSeq = (this._stateSeq || 0) + 1;
      this.state = d;
      this.stateLoaded = true;
      this.pageBackDone();
      this.wakeNote();
      {
        // logo: jedno kolo animace po otevření Manageru a při každém nově spuštěném převodu
        const act = this.totalActiveCount;
        if (this._logoActPrev === undefined || act > this._logoActPrev) this.playLogoFx('cycle');
        this._logoActPrev = act;
      }
      {
        // nový worker čeká na schválení → upozornit (jen při nárůstu, ne při načtení stránky)
        const pend = (((d.security || {}).workers || {}).entries || []).filter(r => r.status === 'pending').length;
        if (this._wkPendPrev !== undefined && pend > this._wkPendPrev) this.toast(this.t('toast_sec_wk_new'), 'warn');
        this._wkPendPrev = pend;
      }
      if (!this._onboardingChecked) {
        this._onboardingChecked = true;
        const isCleanInstall = (
          d.settings?.onboarding_done === false &&
          (d.workers || []).length === 0 &&
          (d.queue || []).length === 0 &&
          (d.analytics?.completed_count || 0) === 0
        );
        if (isCleanInstall) {
          this.openOnboardingWizard(1);
        }
      }
      if (!this.statsWorkersList.some(x => x.worker_name === this.selectedStatsWorker)) {
        this.selectedStatsWorker = this.statsWorkersList[0]?.worker_name || '';
      }
      if (Array.isArray(d.workers)) {
        const nextCapMap = {};
        d.workers.forEach(w => { if (w && w.worker_name) nextCapMap[w.worker_name] = w.capability || 'all'; });
        this.workerCapPrev = nextCapMap;
      }
      const newComp = d.analytics?.completed_count || 0;
      if (newComp !== prevComp && this._histOn) this.fetchHistory();
      const remJobs = this.totalActiveCount + this.totalWaitingCount + this.totalWaitingDiskAll;
      document.title = remJobs > 0 ? `(${remJobs}) HB Manager` : 'HB Manager';
      if (d.settings.ui_lang && ['en', 'cs'].includes(d.settings.ui_lang) && Date.now() > this.langLockUntil) {
        if (this.uiLang !== d.settings.ui_lang) {
          this.uiLang = d.settings.ui_lang;
          localStorage.setItem('hb_ui_lang', this.uiLang);
          document.documentElement.setAttribute('lang', this.uiLang);
        }
      }
      if (d.settings && d.settings.ui_prefs) this.applyUiPrefs(d.settings.ui_prefs);
      if (!this._emptyPulseChecked && Array.isArray(d.queue)) {
        // první načtení stránky rovnou na záložce Workery bez workeru: + jednou zapulzuje (stejně jako při přepnutí záložky)
        this._emptyPulseChecked = true;
        if (this.activeTab === 'workers' && (d.workers || []).length === 0) {
          this.pulseAddWorkerBtn = true;
          clearTimeout(this._pulseAddWorkerTimer);
          this._pulseAddWorkerTimer = setTimeout(() => { this.pulseAddWorkerBtn = false; }, 6000);
        }
      }
      if (!this.bulkDefaultsLoaded && d.settings) {
        if (d.settings.default_staging_mode) this.bulkStagingSelect = d.settings.default_staging_mode;
        if (d.settings.default_power_mode) this.bulkPowerSelect = d.settings.default_power_mode;
        this.bulkDefaultsLoaded = true;
      }
      if (this.activeTab === 'logs') {
        this.fetchLogs();
      }
      this.updateDynamicFavicon();
      this.$nextTick(() => {
        this.checkHeaderWorkersOverflow();
        this.syncPulseAnimations();
        this.listGrow();
      });
    },
    // Dokončené po částech (2.17.0-dev.7): první stránka se ukáže hned, starší úlohy se dočtou na pozadí a co už stránka má,
    // se znovu nestahuje (dřív vždy celá historie najednou, na NASu s tisícem úloh dlouhé čekání). Slib skončí, až je seznam
    // celý; další volání během načítání počká na jedno nové kolo.
    // Celá historie se stahuje, až když ji někdo potřebuje: záložka Dokončené, hledání v ní, odkaz na hotovou úlohu. Do té doby stačí
    // první stránka, ať se záložka otevře hned (2.20.0-dev.18; dřív se stahovala při každém otevření webu ještě před frontou).
    histPart() { return this.historyTotal < 0 || this.historyList.length < this.historyTotal; },
    fetchHistory() {
      this._histOn = true;
      if (this.searchInCompleted) this._histAll = true;
      if (this._histAll && this.histPart()) this.historyLoading = true;
      if (this._histRun) {
        if (!this._histNext) this._histNext = this._histRun.then(() => { this._histNext = null; return this.fetchHistory(); });
        return this._histNext;
      }
      this._histRun = this.historySync().catch(() => {}).then(() => { this._histRun = null; this.historyLoading = false; });
      return this._histRun;
    },
    async historySync() {
      const page = async (off, n, ids) => {
        const r = await this.apiFetch(`/api/v2/history?limit=${n}&offset=${off}${ids ? '&with_ids=1' : ''}`, { cache: 'no-store' });
        return r.ok ? r.json() : null;
      };
      const d = await page(0, 50, true);
      if (!d || !Array.isArray(d.ids)) return;
      const have = new Map(this.historyList.map(h => [h.id, h]));
      const take = (rows) => (rows || []).forEach(h => have.set(h.id, Object.freeze(h)));
      take(d.history);
      // Zmrazený seznam: Vue nevytváří hluboké reaktivní proxy pro tisíce řádků historie
      // (položky se v UI nikdy nemutují) -> výrazně rychlejší render záložky Dokončené.
      const show = () => { this.historyList = Object.freeze(d.ids.filter(id => have.has(id)).map(id => have.get(id))); };
      this.historyTotal = d.ids.length;
      this.historyLoading = Boolean(this._histAll) && d.ids.some(id => !have.has(id));
      show();
      if (!this._histAll) return;
      const STEP = 250;
      for (let off = 0; off < d.ids.length; off += STEP) {
        if (d.ids.slice(off, off + STEP).every(id => have.has(id))) continue;
        const x = await page(off, STEP);
        if (!x) return;
        take(x.history);
        show();
      }
    },
    isSettingsEditLocked() {
      if (this.settingsDirty || this.isSavingSettings) return true;
      if (this.showOnboardingModal || this.addWorkerModal?.open || this.smbModal?.open) return true;
      const ae = typeof document !== 'undefined' ? document.activeElement : null;
      if (this.activeTab === 'settings' && ae && ['INPUT', 'TEXTAREA', 'SELECT'].includes(ae.tagName)) return true;
      return false;
    },
    markSettingsDirty(ev) {
      const tg = ev?.target;
      if (!tg || tg.type === 'file') return;
      if (tg.tagName === 'SELECT' || tg.dataset?.instantSave === '1' || tg.name === 'manual_upload_version') return;
      if (['INPUT', 'TEXTAREA'].includes(tg.tagName)) {
        this.settingsDirty = true;
      }
    },
    discardSettingsChanges() {
      if (this.settingsSnapshot) {
        try {
          const restored = JSON.parse(this.settingsSnapshot);
          this.state.settings = restored;
          if (restored.ui_lang && ['en', 'cs'].includes(restored.ui_lang) && restored.ui_lang !== this.uiLang) {
            this.uiLang = restored.ui_lang;
            localStorage.setItem('hb_ui_lang', this.uiLang);
            document.documentElement.setAttribute('lang', this.uiLang);
          }
        } catch (e) {}
      }
      this.settingsDirty = false;
      const ae = typeof document !== 'undefined' ? document.activeElement : null;
      if (ae && ['INPUT', 'TEXTAREA', 'SELECT'].includes(ae.tagName) && typeof ae.blur === 'function') {
        ae.blur();
      }
    },
    async fetchChangelog() {
      try { const r = await this.apiFetch('/api/v2/changelog'); if (r.ok) { const d = await r.json(); this.changelogText = d.markdown || ''; } } catch (e) {}
    },
    // Řádek logu „[RRRR-MM-DD HH:MM:SS] [ZDROJ] zpráva“ → položka časové osy (Živé logy i Log úlohy v detailu)
    logParser() {
      const re = /^\[(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)\]\s*\[([^\]]+)\]\s*([\s\S]*)$/;
      const errRe = /(chyba|error|selhal|failed|critical|kritick|exception|traceback|✗)/i;
      const warnRe = /(warn|varování|timeout|odkládám|deferring|pauza|paused|waiting_disk|storage guard|přeskočen|skipped|nedostupn|unreachable|retry|zkusím)/i;
      const seenKeys = new Map();
      const hashLine = (str) => {
        let h = 2166136261;
        for (let i = 0; i < str.length; i++) {
          h ^= str.charCodeAt(i);
          h = Math.imul(h, 16777619);
        }
        return (h >>> 0).toString(36);
      };
      // Časy v logu jsou v místním čase toho, kdo je zapsal (Manager v kontejneru bez TZ = UTC, Windows worker = čas PC).
      // Pro společnou časovou osu se přepočítají na čas tohoto prohlížeče (posuny hlásí Manager a workery, 2.14).
      // S10 (2.16.0-dev.16, AUD-5.5c): posuny času z logTzKey (text) – stav se mění každé 2 s, ale přepočet celého logu
      // (až 2000 řádků) jen když se změní posuny nebo samotný log (dřív dvakrát každé 2 s)
      const tz = JSON.parse(this.logTzKey || '{"m":null,"w":[]}');
      const mgrOff = tz.m;
      const wkOff = new Map(tz.w);
      const pad2 = (n) => String(n).padStart(2, '0');
      const toEpoch = (date, time, src) => {
        const [y, mo, d] = date.split('-').map(Number);
        const [h, mi, se] = time.split(':').map(Number);
        const off = src === 'MANAGER' ? mgrOff : (wkOff.has(src) ? wkOff.get(src) : null);
        if (off === null) return new Date(y, mo - 1, d, h, mi, se).getTime();
        return Date.UTC(y, mo - 1, d, h, mi, se) - off * 60000;
      };
      const parse = (raw, fallbackSrc) => {
        const s = String(raw || '');
        const m = s.match(re);
        const src = m ? m[3].trim() : fallbackSrc;
        const msg = m ? m[4] : s;
        let ep = 0, time = '', date = '';
        if (m) {
          ep = toEpoch(m[1], m[2], src);
          const dt = new Date(ep);
          if (Number.isFinite(ep) && !isNaN(dt.getTime())) {
            time = pad2(dt.getHours()) + ':' + pad2(dt.getMinutes()) + ':' + pad2(dt.getSeconds());
            date = dt.getFullYear() + '-' + pad2(dt.getMonth() + 1) + '-' + pad2(dt.getDate());
          } else {
            ep = 0; time = m[2]; date = m[1];
          }
        }
        const lvl = errRe.test(msg) ? 'err' : (warnRe.test(msg) ? 'warn' : 'info');
        const baseKey = fallbackSrc + '-' + hashLine(s) + '-' + s.length;
        const occ = (seenKeys.get(baseKey) || 0) + 1;
        seenKeys.set(baseKey, occ);
        return { ts: date ? (date + ' ' + time) : '', ep, time, date, src, msg, lvl, pr: LOG_PROGRESS_RE.test(msg), raw: s, key: baseKey + '-' + occ };
      };
      return parse;
    },
    sortLogEntries(list) { return list.map((e, i) => ({ ...e, ord: i })).sort((a, b) => (a.ep === b.ep ? a.ord - b.ord : a.ep - b.ep)); },
    async setLogsRange(k) {
      this.logsRange = k;
      this.logsShown = LOGS_PAGE;
      this.logsNewCount = 0;
      if (k === 'live') { this.logsHist = { ...this.logsHist, mgr: [], wrk: [], err: false, truncated: false }; this.scrollLogsToBottom(); return; }
      await this.fetchLogHistory();
      this.scrollLogsToBottom();
    },
    async fetchLogHistory() {
      const k = this.logsRange;
      if (k === 'live') return;
      const seq = this._logHistSeq = (this._logHistSeq || 0) + 1;
      this.logsHist = { ...this.logsHist, loading: true, err: false };
      let d = null;
      try {
        const r = await this.apiFetch(`/api/v2/logs/history?hours=${Number(k) * 24}`, { cache: 'no-store' });
        if (r && r.ok) d = await r.json();
      } catch (e) { d = null; }
      if (seq !== this._logHistSeq || this.logsRange !== k) return;     // mezitím jiné období
      this.logsHist = d ? { mgr: Object.freeze(d.manager || []), wrk: Object.freeze(d.workers || []), from: Date.now() - Number(k) * 86400000, truncated: Boolean(d.truncated), loading: false, err: false }
        : { ...this.logsHist, loading: false, err: true };
    },
    logsShowOlder() {
      const el = this.$refs.logsContainer;
      const h = el ? el.scrollHeight : 0, top = el ? el.scrollTop : 0;
      this.logsShown += LOGS_PAGE;
      this.$nextTick(() => { if (el) el.scrollTop = top + el.scrollHeight - h; });      // čtený řádek zůstane na místě
    },
    // Log jedné úlohy v jejím detailu (2.17.0-dev.14): Manager i worker, bez řádků s procenty, i u hotové úlohy
    async toggleJobLog(jid) {
      const L = this.inspectLog;
      if (L.open) { this.inspectLog = { id: 0, open: false, loading: false, err: false, rows: [] }; return; }
      this.inspectLog = { id: jid, open: true, loading: true, err: false, rows: [] };
      let d = null;
      try {
        const r = await this.apiFetch(`/api/v2/logs/history?job_id=${jid}`, { cache: 'no-store' });
        if (r && r.ok) d = await r.json();
      } catch (e) { d = null; }
      if (this.inspectLog.id !== jid || !this.inspectLog.open) return;
      const p = this.logParser();
      const rows = d ? this.sortLogEntries((d.manager || []).map(l => p(l, 'MANAGER')).concat((d.workers || []).map(l => p(l, 'W')))) : [];
      this.inspectLog = { id: jid, open: true, loading: false, err: !d, rows: Object.freeze(rows) };
    },
    logDayLabel(e) {
      const d = new Date(e.ep);
      return isNaN(d.getTime()) ? e.date : d.toLocaleDateString(this.uiLang === 'cs' ? 'cs-CZ' : 'en-GB', { weekday: 'long', day: 'numeric', month: 'numeric', year: 'numeric' });
    },
    logEntryText(e) { return (e.date && e.time) ? `[${e.date} ${e.time}] [${e.src}] ${e.msg}` : e.raw; },
    copyJobLog() {
      const rows = this.inspectLog.rows;
      if (rows.length) this.copyPath(rows.map(e => this.logEntryText(e)).join('\n'), '', this.t('toast_logs_copied', rows.length));
    },
    async fetchLogs() {
      if (this.isFetchingLogs) return;
      this.isFetchingLogs = true;
      const ctrl = new AbortController();
      const tid = setTimeout(() => ctrl.abort(), 6000);
      try {
        const r = await this.apiFetch('/api/v2/logs?worker_name=ALL', { cache: 'no-store', signal: ctrl.signal });
        if (r.ok) {
          const before = this.visibleLogEntries.length;
          const lastKey = before ? this.visibleLogEntries[before - 1].raw : '';
          const nd = await r.json();
          // S10 (2.16.0-dev.16, AUD-5.5c): beze změny logu nic nepřepisovat (přepočet a překreslení až 2000 řádků)
          const sig = (d) => {
            const m = (d && d.manager_logs) || [], w = (d && d.worker_logs) || [];
            return m.length + '|' + w.length + '|' + (m[m.length - 1] || '') + '|' + (w[w.length - 1] || '') + '|' + (m[0] || '') + '|' + (w[0] || '')
              + '|' + ((d && d.workers_with_logs) || []).join(',');
          };
          if (sig(nd) === sig(this.logsData)) return;
          this.logsData = nd;
          if (this.logsAutoScroll && !this.logsUserScrolled) {
            this.scrollLogsToBottom();
          } else {
            // uživatel čte starší řádky -> neposouvat, jen ukázat počet nových
            const arr = this.visibleLogEntries;
            let idx = -1;
            for (let i = arr.length - 1; i >= 0; i--) { if (arr[i].raw === lastKey) { idx = i; break; } }
            const added = idx >= 0 ? (arr.length - 1 - idx) : 0;
            if (added > 0) this.logsNewCount += added;
          }
        }
      } catch (e) {
      } finally {
        clearTimeout(tid);
        this.isFetchingLogs = false;
      }
    },
    workerActiveJobs(w) {
      const act = RUNNING_STATES.concat(['WAITING_DISK']);
      return (this.state?.queue || []).filter(j => j.worker_name === w.worker_name && act.includes(j.status));
    },
    // Ikona a popis systému workeru (stejné v Monitoringu i na záložce Workery)
    workerOsInfo(w) {
      const d = w?.telemetry?.diag || {};
      const os = String(d.os || '').trim();
      const archSfx = this.workerArchLabel(w) ? ` · ${this.workerArchLabel(w)}` : '';
      // 2.15.0-dev.21: offline worker po restartu Manageru = údaje z posledního spojení (Manager je má v databázi)
      const cachedSfx = Number(w?.info_cached_ts || 0) > 0 ? '\n' + this.t('w_info_cached', this.formatDateTime(Number(w.info_cached_ts) * 1000)) : '';
      if (w?.is_windows === true) {
        return { icon: 'windows', label: (/^Windows\s+\d+/i.test(os) ? os : 'Windows') + archSfx + cachedSfx };
      }
      if (w?.is_windows === false) {
        const host = String(d.host_os || '').trim();
        return { icon: 'docker', label: 'Linux · Docker' + (host ? ` (${host})` : '') + archSfx + cachedSfx };
      }
      // systém neznámý (Manager od workeru ještě nemá hlášení) – dřív ikona Windows
      return { icon: 'server', label: this.t('w_os_unknown') };
    },
    // Architektura procesoru workeru (podpora ARM, 2.13.0): 'amd64' = x86-64, 'arm64' = 64bitový ARM.
    // Starší workery ji neposílají → amd64 (Manager posílá w.arch už normalizovanou).
    workerArch(w) {
      return String(w?.arch || w?.telemetry?.diag?.arch || 'amd64').toLowerCase();
    },
    // Štítek jen pro jinou architekturu než x86-64 (u běžných PC by byl jen šum)
    workerArchLabel(w) {
      const a = this.workerArch(w);
      if (a === 'amd64') return '';
      return ({ arm64: 'ARM64', arm: 'ARM 32-bit', '386': 'x86 32-bit' })[a] || a.toUpperCase();
    },
    // IP workeru: Windows / Linux s host sítí pošle svou skutečnou adresu (rozhraní k Manageru);
    // dockerová vnitřní (172.16–31.x) u Linuxu se nahradí adresou, kterou vidí Manager
    workerIpInfo(w) {
      const net = w?.telemetry?.diag?.net || {};
      const isDockerNet = (ip) => w?.is_windows === false && /^172\.(1[6-9]|2\d|3[01])\./.test(ip || '');
      let ip = String(net.route_ip || '').trim();
      if (!ip || isDockerNet(ip)) ip = String(w?.seen_ip || '').trim();
      if (ip === '127.0.0.1' || ip === '::1') ip = '';
      const others = (Array.isArray(net.ips) ? net.ips : []).filter(x => x && x !== ip && !isDockerNet(x)).slice(0, 6);
      return { ip, others };
    },
    async copyWorkerIp(ip) {
      if (!ip) return;
      let ok = false;
      try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(ip); ok = true; } } catch (e) { ok = false; }
      if (!ok) {
        // http:// v LAN nemá clipboard API → záložní kopírování přes skryté pole
        try {
          const ta = document.createElement('textarea');
          ta.value = ip; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
          document.body.appendChild(ta); ta.select(); ok = document.execCommand('copy'); document.body.removeChild(ta);
        } catch (e) { ok = false; }
      }
      if (ok) this.toast(this.t('toast_ip_copied', ip));
    },
    formatLastSeen(ts) {
      const n = Number(ts || 0);
      if (!n) return '?';
      const d = new Date(n * 1000);
      const now = new Date();
      const pad = (x) => String(x).padStart(2, '0');
      const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
      return d.toDateString() === now.toDateString() ? hm : `${d.getDate()}. ${d.getMonth() + 1}. ${hm}`;
    },
    isLogSourceOn(src) { return (this.logSources || []).includes(src); },
    setLogSources(list) {
      this.logSources = Array.from(new Set(list || []));
      this.saveUiPref('log_sources', this.logSources);
      this.$nextTick(() => this.scrollLogsToBottom());
    },
    toggleLogSource(src) {
      const cur = new Set(this.logSources || []);
      if (cur.has(src)) cur.delete(src); else cur.add(src);
      this.setLogSources(Array.from(cur));
    },
    openWorkerLogs(name) {
      this.switchTab('logs');
      this.setLogSources(['MANAGER', name]);
      this.fetchLogs();
    },
    logSourceColor(src) {
      if (src === 'MANAGER') return '#38bdf8';
      const pal = ['#34d399', '#fbbf24', '#f472b6', '#a3e635', '#fb923c', '#2dd4bf', '#c084fc', '#f87171', '#facc15', '#60a5fa'];
      let h = 0;
      for (const ch of String(src || '')) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
      return pal[h % pal.length];
    },
    onLogsScroll(ev) {
      const el = ev?.target;
      if (!el) return;
      const nearBottom = (el.scrollHeight - el.scrollTop - el.clientHeight) < 40;
      this.logsUserScrolled = !nearBottom;
      if (nearBottom) this.logsNewCount = 0;
    },
    scrollLogsToBottom() {
      this.$nextTick(() => {
        const el = this.$refs.logsContainer;
        if (el) el.scrollTop = el.scrollHeight;
        this.logsUserScrolled = false;
        this.logsNewCount = 0;
      });
    },
    downloadLogs() {
      // Stejné časy jako na obrazovce (2.14): čas prohlížeče místo původních časů zdrojů (Manager / Linux v UTC, Windows místní čas)
      const offMin = -new Date().getTimezoneOffset();
      const pad2 = (n) => String(Math.floor(Math.abs(n))).padStart(2, '0');
      let tzName = '';
      try { tzName = Intl.DateTimeFormat().resolvedOptions().timeZone || ''; } catch (e) { tzName = ''; }
      const tzLbl = `UTC${offMin < 0 ? '-' : '+'}${pad2(offMin / 60)}:${pad2(offMin % 60)}${tzName ? ' (' + tzName + ')' : ''}`;
      const head = '# ' + this.t('logs_download_tz', tzLbl);
      const lines = [head].concat(this.filteredLogEntries.map(e => this.logEntryText(e))).join('\n') + '\n';
      const blob = new Blob([lines], { type: 'text/plain;charset=utf-8' });
      const d = new Date();
      const pad = (n) => String(n).padStart(2, '0');
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `hb-cluster-log-${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}.txt`;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    },
    escHtml(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]); },
    copyLogs() {
      const txt = this.filteredLogEntries.map(e => this.logEntryText(e)).join('\n');
      if (!txt) return;
      this.copyPath(txt, '', this.t('toast_logs_copied', this.filteredLogEntries.length));
      this.copiedKey = 'logs';
      clearTimeout(this._copiedTimer);
      this._copiedTimer = setTimeout(() => { if (this.copiedKey === 'logs') this.copiedKey = ''; }, 2200);
    },
    async triggerClearLogs() {
      if (this.requireTwoClickConfirm && !this.confirmingClearLogs) {
        this.confirmingClearLogs = true;
        setTimeout(() => { this.confirmingClearLogs = false; }, 4000);
        return;
      }
      this.confirmingClearLogs = false;
      // 2.16.0-dev.18 (N11): s vybranými zdroji jen jejich log (dřív vždy všechno)
      const sel = (this.logSources || []).map(s => (s === 'MANAGER' ? 'manager' : s));
      await this.clearLogs(sel.length ? sel : ['all']);
    },
    async clearLogs(targets) {
      let ok = true;
      for (const target of [].concat(targets)) {
        const r = await this.apiFetch('/api/v2/logs/clear', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target }) });
        ok = ok && Boolean(r && r.ok);
      }
      if (ok) this.toast(this.t('toast_logs_cleared')); else this.toast(this.t('toast_action_failed'), 'error');
      this.logsNewCount = 0;
      this.fetchLogs();
      this.fetchLogHistory();
    },
    triggerDestructiveAction(jid, act) {
      if (Date.now() < this.rowShiftFreezeUntil) return;
      if (this.requireTwoClickConfirm && this.confirmingMap[jid] !== act) {
        this.confirmingMap[jid] = act;
        if (this.confirmTimers[jid]) clearTimeout(this.confirmTimers[jid]);
        this.confirmTimers[jid] = setTimeout(() => { if (this.confirmingMap[jid] === act) delete this.confirmingMap[jid]; }, 3500);
        return;
      }
      delete this.confirmingMap[jid];
      this.rowShiftFreezeUntil = Date.now() + 450;
      this.jobAction(jid, act);
    },
    renumberLocalQueue(list) {
      let c = 1;
      for (const it of list) {
        if (it.status === 'WAITING' || it.status === 'PAUSED') it.priority = c++;
      }
    },
    async jobAction(jid, act) {
      if (this.busyJobs[jid]) return;
      this.busyJobs[jid] = true;
      this.pausePollingUntil = Date.now() + 1200;
      const q = [...this.state.queue];
      const idx = q.findIndex(j => j.id === jid);
      if (idx !== -1) {
        if (act === 'delete') { q.splice(idx, 1); this.selectedIds = this.selectedIds.filter(x => x !== jid); }
        else if (act === 'cancel') { q[idx].status = 'CANCELLED'; q[idx].is_paused = false; }
        else if (act === 'freeze') { q[idx].is_paused = true; }
        else if (act === 'unfreeze') { q[idx].is_paused = false; }
        else if (act === 'pause') {
          if (RUNNING_STATES.includes(q[idx].status)) q[idx].is_paused = true;
          else q[idx].status = 'PAUSED';
        }
        else if (act === 'resume' || act === 'requeue') {
          if (RUNNING_STATES.includes(q[idx].status)) {
            q[idx].is_paused = false;
          } else {
            // odložená se vrátí na své místo (kolik čekajících je před ní, ví Manager), ostatní na začátek (2.19.0-dev.1)
            const it = q[idx], waits = it.status === 'WAITING', at = it.status === 'PAUSED' ? Number(it.back_at || 0) : 0;
            it.status = 'WAITING'; it.is_paused = false; it.progress = 0; it.attempt_count = 0; it.error_code = '';
            if (!waits) {
              q.splice(idx, 1);
              const fIdx = q.findIndex(x => !RUNNING_STATES.includes(x.status) && x.status !== 'WAITING_DISK');
              q.splice((fIdx >= 0 ? fIdx : q.length) + at, 0, it);
            }
          }
        } else if (act === 'release_disk') {
          q[idx].status = 'COPYING';
        } else if (act === 'no_premux' || act === 'premux_on') {
          q[idx].no_premux = act === 'no_premux';
        } else if (act === 'cut_ok') {
          q[idx].cut = { ...q[idx].cut, ok: true };
        } else if (act === 'up' && idx > 0) { [q[idx - 1], q[idx]] = [q[idx], q[idx - 1]]; }
        else if (act === 'down' && idx < q.length - 1) { [q[idx + 1], q[idx]] = [q[idx], q[idx + 1]]; }
        else if (act === 'to_top') {
          const [it] = q.splice(idx, 1);
          const fIdx = q.findIndex(x => !RUNNING_STATES.includes(x.status));
          q.splice(fIdx >= 0 ? fIdx : 0, 0, it);
        } else if (act === 'to_bottom') { const [it] = q.splice(idx, 1); q.push(it); }
        this.renumberLocalQueue(q);
        this.state.queue = q;
        this.updateDynamicFavicon();
      }
      try {
        const r = await this.apiFetch('/api/v2/jobs/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ job_ids: [jid], action: act }) });
        const d = (r && r.ok) ? await r.json().catch(() => ({})) : {};
        if (act === 'release_disk' && d.lost_count > 0) {
          this.toast(this.t('toast_held_output_lost'), 'warn');
        }
      } finally {
        delete this.busyJobs[jid];
        this.pausePollingUntil = Date.now() + 300;
        this.fetchState(true);
      }
    },
    async triggerBulkAction(act) {
      if (!this.selectedIds.length) return;
      const isDestructive = (act === 'cancel' || act === 'delete');
      if (isDestructive && this.requireTwoClickConfirm && this.confirmingBulkAction !== act) {
        this.confirmingBulkAction = act;
        if (this._bulkConfirmTimer) clearTimeout(this._bulkConfirmTimer);
        this._bulkConfirmTimer = setTimeout(() => { if (this.confirmingBulkAction === act) this.confirmingBulkAction = ''; }, 4000);
        return;
      }
      this.confirmingBulkAction = '';
      if (this._bulkConfirmTimer) { clearTimeout(this._bulkConfirmTimer); this._bulkConfirmTimer = null; }
      return this.bulkAction(act);
    },
    async bulkAction(act) {
      if (!this.selectedIds.length) return;
      const ids = [...this.selectedIds];
      this.pausePollingUntil = Date.now() + 1500;
      const eff = (act === 'resume') ? 'requeue' : act;
      const r = await this.apiFetch('/api/v2/jobs/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ job_ids: ids, action: eff }) });
      if (r && r.ok) {
        this.selectedIds = [];
      } else {
        this.toast(this.t('toast_action_failed'), 'error');
      }
      this.pausePollingUntil = 0; this.fetchState(true);
    },
    // Zaškrtávátka ve frontě i v Dokončených: Shift + kliknutí dá celému úseku od posledního kliknutí stav kliknutého řádku
    // (zaškrtnutí zaškrtne celý úsek, odškrtnutí odškrtne). Poslední kliknutí se pamatuje podle ID, takže úsek sedí i po
    // obnovení seznamu; když řádek v seznamu už není (jiná stránka, filtr), je to obyčejné kliknutí.
    rangeSelect(list, selected, lastId, id, ev) {
      const on = !selected.includes(id);
      const ids = (list || []).map(x => x.id);
      const a = lastId == null ? -1 : ids.indexOf(lastId);
      const b = ids.indexOf(id);
      const set = new Set(selected);
      if (ev && ev.shiftKey && a >= 0 && b >= 0) {
        ids.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(x => (on ? set.add(x) : set.delete(x)));
        try { window.getSelection()?.removeAllRanges(); } catch (e) { /* bez výběru textu */ }
      } else if (on) {
        set.add(id);
      } else {
        set.delete(id);
      }
      return Array.from(set);
    },
    toggleSelectJob(jid, idx, ev) {
      const visibleList = this.activeTab === 'queue' ? this.paginatedOtherJobs : this.otherJobs;
      this.selectedIds = this.rangeSelect(visibleList, this.selectedIds, this.lastCheckedId, jid, ev);
      this.lastCheckedId = jid;
    },
    toggleSelectHistory(hid, ev) {
      this.selectedHistoryIds = this.rangeSelect(this.paginatedHistory, this.selectedHistoryIds, this.lastHistoryCheckedId, hid, ev);
      this.lastHistoryCheckedId = hid;
    },
    selectAllVisibleWaiting() {
      const visibleList = this.activeTab === 'queue' ? this.paginatedOtherJobs : this.otherJobs;
      this.selectedIds = visibleList.map(j => j.id);
    },
    initSortable() {
      if (QUEUE_SORT.s) {
        try { QUEUE_SORT.s.destroy(); } catch (e) { /* nic */ }
        QUEUE_SORT.s = null;
      }
      const el = this.$refs.sortableContainer;
      if (!el || typeof Sortable === 'undefined') return;
      let next = null;
      QUEUE_SORT.s = new Sortable(el, {
        handle: '.drag-handle', animation: 150, ghostClass: 'sortable-ghost', dragClass: 'sortable-drag',
        disabled: !this.canDragReorder,
        onStart: (evt) => { this.isDragging = true; next = evt.item.nextSibling; },
        onEnd: async (evt) => {
          this.isDragging = false;
          // P2: Sortable jen přesunul uzel – vrátit ho zpět (pořadí vykreslí Vue z dat), jinak se Vue a DOM rozejdou
          try { el.insertBefore(evt.item, next); } catch (e) { /* nic */ }
          if (!this.canDragReorder || evt.oldIndex === evt.newIndex) return;
          const sub = [...this.paginatedOtherJobs];
          const [mv] = sub.splice(evt.oldIndex, 1);
          sub.splice(evt.newIndex, 0, mv);
          const st = this.enablePagination ? (this.queuePage - 1) * this.perPage : 0;
          const all = [...this.otherJobs];
          all.splice(st, sub.length, ...sub);
          this.pausePollingUntil = Date.now() + 1500;
          const r = await this.apiFetch('/api/v2/jobs/reorder', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ordered_ids: all.map(j => j.id) }) });
          if (!r || !r.ok) this.toast(this.t('toast_action_failed'), 'error');
          this.pausePollingUntil = 0; this.fetchState(true);
        }
      });
    },
    async inspectJob(jid) {
      const r = await this.apiFetch(`/api/v2/jobs/${jid}/inspect`);
      if (r.ok) { this.inspectLog = { id: 0, open: false, loading: false, err: false, rows: [] }; this.inspectModal.data = await r.json(); this.inspectModal.open = true; this.pushModalHistory(); }
    },
    async openDuplicatesModal() {
      const r = await this.apiFetch('/api/v2/jobs/duplicates');
      if (r.ok) {
        const d = await r.json();
        if (!d.exact_groups.length && !d.diff_groups.length) { this.toast(this.t('toast_no_dups')); return; }
        this.dupModal.exact = d.exact_groups; this.dupModal.diff = d.diff_groups; this.dupModal.includeDiff = false; this.dupModal.armed = ''; this.dupModal.open = true; this.pushModalHistory();
      }
    },
    async resolveDuplicates(act) {
      // 2.16.0-dev.15 (P26): nevratné smazání duplicit na dvě kliknutí, s počtem a hlášením (dřív na jedno kliknutí bez
      // hlášení, i když nebylo co smazat)
      if (act === 'delete' && !this.dupDeleteCount) return;
      if (this.requireTwoClickConfirm && this.dupModal.armed !== act) {
        this.dupModal.armed = act;
        clearTimeout(this._dupArmTimer);
        this._dupArmTimer = setTimeout(() => { this.dupModal.armed = ''; }, 4000);
        return;
      }
      this.dupModal.armed = '';
      const r = await this.apiFetch('/api/v2/jobs/duplicates/resolve', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: act, keep_mode: this.dupModal.keepMode, include_diff: this.dupModal.includeDiff })
      });
      if (r && r.ok) {
        const d = await r.json().catch(() => ({}));
        this.toast(act === 'delete' ? this.t('toast_dup_deleted', d.deleted || 0) : this.t('toast_dup_renamed', d.renamed || 0), 'success');
        this.dupModal.open = false;
        this.fetchState(true);
      } else {
        this.toast(this.t('toast_action_failed'), 'error');
      }
    },
    async clusterAction(act) {
      this.pausePollingUntil = Date.now() + 1500;
      const r = await this.apiFetch('/api/v2/cluster/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: act }) });
      if (!r || !r.ok) {
        this.toast(this.t('toast_action_failed'), 'error');
      } else {
        const d = await r.json().catch(() => ({}));
        if (act === 'release_all_disk') {
          if (d.lost_count > 0) this.toast(this.t('toast_held_output_lost'), 'warn');
          else this.toast(this.t('try_upload_all_now'));
        }
      }
      this.pausePollingUntil = 0;
      this.fetchState(true);
      if (this.activeTab === 'history') this.fetchHistory();
    },
    async saveGlobalSettings(showToast = true) {
      if (this.state && this.state.settings) {
        this.state.settings.ui_lang = this.uiLang;
      }
      this._settingsMutationSeq = (this._settingsMutationSeq || 0) + 1;
      this.isSavingSettings = true;
      this.pausePollingUntil = Date.now() + 3000;
      const wantPm = Boolean((this.state.settings || {}).smart_premux);
      try {
        const r = await this.apiFetch('/api/v2/cluster/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'update_settings', settings: this.state.settings }) });
        const d = r.ok ? await r.json().catch(() => ({})) : {};
        if (r.ok && d.ok !== false) {
          const pmRefused = wantPm && d.smart_premux === false;      // Manager Pre-Mux nezapnul (žádný worker ho neumí) – netvrdit „Uloženo“
          if (d.smart_premux !== undefined) this.state.settings.smart_premux = d.smart_premux;
          this.settingsSnapshot = JSON.stringify(this.state.settings);
          this.settingsDirty = false;
          this.pausePollingUntil = Date.now() + 1200;
          if (pmRefused) this.toast(this.t('toast_premux_req'), 'warn');
          else if (showToast && !this.markSaved()) this.toast(this.t('toast_settings_saved'));
          return true;
        }
        this.toast(d.detail || this.t('toast_settings_save_failed'), 'error');
        return false;
      } finally {
        this.isSavingSettings = false;
      }
    },
    openSmbModal() {
      const s = this.state.settings || {};
      const rawUser = (s.smb_username || '').trim();
      let dom = '';
      let usr = rawUser;
      if (rawUser.includes('\\')) {
        const idx = rawUser.indexOf('\\');
        dom = rawUser.slice(0, idx).trim();
        usr = rawUser.slice(idx + 1).trim();
      }
      this.smbSettingsTest = { running: false, result: null };
      this.confirmingClearSmb = false;
      this.smbModal = {
        tested: false,
        open: true,
        domain: dom,
        username: usr,
        password: s.smb_password || '',
        showPassword: false
      };
      this.pushModalHistory();
    },
    async saveSmbModal() {
      const m = this.smbModal;
      const u = (m.username || '').trim();
      const d = (m.domain || '').trim();
      const combinedUser = (d && u && !u.includes('\\')) ? `${d}\\${u}` : u;
      if (!this.state.settings) this.state.settings = {};
      this.state.settings.smb_username = combinedUser;
      this.state.settings.smb_password = m.password || '';
      this.addWorkerModal.smbUsername = combinedUser;
      this.addWorkerModal.smbPassword = m.password || '';
      const ok = await this.saveGlobalSettings();
      if (ok) {
        // Uložit a rovnou otestovat Windows cesty s novým účtem; výsledek se ukáže přímo v okně.
        m.tested = true;
        await this.testSmbSettingsCard();
      }
    },
    async triggerClearSmbModal() {
      if (this.requireTwoClickConfirm && !this.confirmingClearSmb) {
        this.confirmingClearSmb = true;
        if (this._clearSmbTimer) clearTimeout(this._clearSmbTimer);
        this._clearSmbTimer = setTimeout(() => { this.confirmingClearSmb = false; }, 4000);
        return;
      }
      this.confirmingClearSmb = false;
      if (this._clearSmbTimer) { clearTimeout(this._clearSmbTimer); this._clearSmbTimer = null; }
      return this.clearSmbModal();
    },
    async clearSmbModal() {
      if (!this.state.settings) this.state.settings = {};
      this.state.settings.smb_username = '';
      this.state.settings.smb_password = '';
      this.smbModal = { open: false, domain: '', username: '', password: '', showPassword: false };
      this.addWorkerModal.smbUsername = '';
      this.addWorkerModal.smbPassword = '';
      await this.saveGlobalSettings();
    },
    async testSmbSettingsCard() {
      const s = this.state.settings || {};
      this._settingsMutationSeq = (this._settingsMutationSeq || 0) + 1;
      this.smbSettingsTest = { running: true, result: null };
      // Tlačítko ukládá jen cesty a přihlášení SMB (2.16.0-dev.15, P27): ostatní rozepsané změny zůstanou neuložené
      const sent = {
        win_default_inputs_dir: (s.win_default_inputs_dir || '').trim(),
        win_default_outputs_dir: (s.win_default_outputs_dir || '').trim(),
        smb_username: (s.smb_username || '').trim(),
        smb_password: s.smb_password || '',
        linux_default_inputs_dir: (s.linux_default_inputs_dir || '').trim(),
        linux_default_outputs_dir: (s.linux_default_outputs_dir || '').trim(),
        linux_default_temp_dir: (s.linux_default_temp_dir || '').trim()
      };
      try {
        const r = await this.apiFetch('/api/v2/settings/test_smb_and_save', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(sent)
        }, 60000);
        if (!r.ok) {
          this.smbSettingsTest = { running: false, result: { ok: false, rows: [{ label: 'Manager', ok: false, detail: this.t('toast_mgr_unreachable') }] } };
          return;
        }
        const d = await r.json().catch(() => ({}));
        let snap = {};
        try { snap = JSON.parse(this.settingsSnapshot || '{}') || {}; } catch (e) { snap = {}; }
        Object.assign(snap, sent);
        this.settingsSnapshot = JSON.stringify(snap);
        const cur = this.state.settings || {};
        this.settingsDirty = [...new Set([...Object.keys(cur), ...Object.keys(snap)])]
          .some(k => JSON.stringify(cur[k] ?? null) !== JSON.stringify(snap[k] ?? null));
        this.smbSettingsTest = {
          running: false,
          result: {
            ok: Boolean(d.ok),
            rows: [
              { label: 'Inputs', path: d.win_in?.path, ok: Boolean(d.win_in?.ok), skipped: Boolean(d.win_in?.skipped), detail: d.win_in?.detail || '' },
              { label: 'Outputs', path: d.win_out?.path, ok: Boolean(d.win_out?.ok), skipped: Boolean(d.win_out?.skipped), detail: d.win_out?.detail || '' }
            ]
          }
        };
        this.toast(d.ok ? this.t('toast_smb_test_ok') : this.t('toast_smb_test_fail'), d.ok ? 'info' : 'warn');
      } catch (e) {
        this.smbSettingsTest = { running: false, result: { ok: false, rows: [{ label: 'Error', ok: false, detail: String(e) }] } };
      }
    },
    defaultSlotsForCap(cap) {
      const c = String(cap || 'all').toLowerCase();
      if (c === 'sd' || c === '720p') return 1;
      if (c === '1080p') return 2;
      return 4;
    },
    async onWorkerCapabilityChange(w) {
      const prevCap = this.workerCapPrev[w.worker_name] || 'all';
      const oldDef = this.defaultSlotsForCap(prevCap);
      const newDef = this.defaultSlotsForCap(w.capability);
      if (parseInt(w.max_slots, 10) === oldDef && !(this.sqOn && newDef > oldDef)) {       // s chytrou frontou smí 4K i méně slotů (běží samo)
        w.max_slots = newDef;
      }
      this.workerCapPrev[w.worker_name] = w.capability || 'all';
      await this.saveWorkerPolicy(w);
    },
    getWorkerCpuTopology(w) {
      const diag = w?.telemetry?.diag || {};
      const topo = diag.cpu_topology || {};
      const tot = Math.max(1, parseInt(topo.total_threads || w?.telemetry?.cores_total || w?.telemetry?.cores || 8, 10) || 8);
      const phys = Math.max(1, parseInt(topo.physical_cores || diag.physical_cores || tot, 10) || tot);
      const isHybrid = Boolean(topo.is_hybrid ?? diag.is_hybrid_cpu);
      const hasSmt = Boolean(topo.has_smt ?? diag.has_smt ?? (tot > phys));
      const eIndices = Array.isArray(topo.e_core_indices) ? topo.e_core_indices : [];
      const pIndices = Array.isArray(topo.p_core_indices) && topo.p_core_indices.length > 0
        ? topo.p_core_indices
        : Array.from({ length: tot }, (_, i) => i).filter(i => !eIndices.includes(i));
      const noSmtIndices = Array.isArray(topo.no_smt_indices) && topo.no_smt_indices.length > 0
        ? topo.no_smt_indices
        : (hasSmt ? Array.from({ length: tot }, (_, i) => i).filter(i => i % 2 === 0) : Array.from({ length: tot }, (_, i) => i));
      return {
        is_hybrid: isHybrid,
        total_threads: tot,
        physical_cores: phys,
        has_smt: hasSmt,
        p_core_indices: pIndices,
        e_core_indices: eIndices,
        no_smt_indices: noSmtIndices,
        p_core_count: pIndices.length,
        e_core_count: eIndices.length || parseInt(diag.e_core_count || 0, 10) || 0
      };
    },
    formatWorkerCpuTopoBadge(w) {
      const t = this.getWorkerCpuTopology(w);
      if (t.is_hybrid) {
        return `${t.physical_cores}C/${t.total_threads}T (P:${t.p_core_count}t | E:${t.e_core_count}t)`;
      }
      if (t.has_smt) {
        return `${t.physical_cores}C/${t.total_threads}T (HT/SMT)`;
      }
      return `${t.total_threads}C/${t.total_threads}T`;
    },
    getWorkerCustomCoresList(w) {
      const t = this.getWorkerCpuTopology(w);
      const raw = (Array.isArray(w?.custom_cores) && w.custom_cores.length > 0)
        ? w.custom_cores
        : ((Array.isArray(w?.telemetry?.custom_cores) && w.telemetry.custom_cores.length > 0) ? w.telemetry.custom_cores : []);
      const valid = raw.map(x => parseInt(x, 10)).filter(x => Number.isInteger(x) && x >= 0 && x < t.total_threads);
      if (valid.length > 0) return Array.from(new Set(valid)).sort((a, b) => a - b);
      return Array.from({ length: t.total_threads }, (_, i) => i);
    },
    isWorkerCoreSelected(w, idx) {
      return this.getWorkerCustomCoresList(w).includes(idx);
    },
    isWorkerCoreECore(w, idx) {
      const t = this.getWorkerCpuTopology(w);
      return t.is_hybrid && t.e_core_indices.includes(idx);
    },
    // Kolečko „Nastavení workeru“ (všichni workeři): rozlišení, staging, lokální disk, jádra CPU, u Windows i integrace
    // Panel Nastavení workeru se sám zasune, když nad kartou workeru minutu nebyla myš
    // (ne když je v něm rozepsaná a neuložená Windows integrace nebo v něm je kurzor v poli).
    touchWorkerPanel(w) {
      if (!w || !w.worker_name || !this.expandedWorkerSettings[w.worker_name]) return;
      (this._panelSeen = this._panelSeen || {})[w.worker_name] = Date.now();   // nereaktivně – bez překreslování
    },
    workerWinDraftDirty(w) {
      const d = this.workerWinDrafts[w.worker_name];
      if (!d) return false;
      const ws = w.windows_settings || {};
      const s = this.state.settings || {};
      return d.autostart_mode !== (ws.autostart_mode || 'after_login') || d.smb_server !== (ws.smb_server || '') ||
        d.smb_user !== (ws.smb_user || s.smb_username || '') || d.smb_pass !== (ws.smb_pass || s.smb_password || '') ||
        d.desktop_shortcut !== (ws.desktop_shortcut !== false) || d.start_menu_shortcut !== (ws.start_menu_shortcut !== false) ||
        d.tray_minimize !== (ws.tray_minimize !== false) || d.sleep_prevention_mode !== (ws.sleep_prevention_mode || 'encoding') ||
        d.skip_tray_prompt !== Boolean(ws.skip_tray_prompt) || d.wake_check !== (ws.wake_check !== false);
    },
    closeIdleWorkerPanels() {
      const now = Date.now();
      const seen = this._panelSeen || {};
      (this.state.workers || []).forEach(w => {
        const n = w.worker_name;
        if (!this.expandedWorkerSettings[n]) return;
        if (!seen[n]) { seen[n] = now; this._panelSeen = seen; return; }
        if (now - seen[n] < 60000) return;
        const card = document.querySelector(`[data-worker-card="${CSS.escape(n)}"]`);
        if (card && (card.matches(':hover') || card.contains(document.activeElement))) { seen[n] = now; return; }
        if (w.is_windows === true && this.workerWinDraftDirty(w)) return;
        this.toggleWorkerSettingsPanel(w);
        delete seen[n];
      });
    },
    toggleWorkerSettingsPanel(w) {
      if (!w || !w.worker_name) return;
      const open = !this.expandedWorkerSettings[w.worker_name];
      if (open) (this._panelSeen = this._panelSeen || {})[w.worker_name] = Date.now();
      if (w.is_windows === true && Boolean(this.expandedWinSettings[w.worker_name]) !== open) this.toggleWorkerWinSettings(w);
      this.expandedWorkerSettings[w.worker_name] = open;
    },
    onWorkerPowerModeChange(w) {
      this.saveWorkerPolicy(w);   // výběr jader se u CUSTOM ukáže přímo v části Procesor
    },
    // Hodiny režimu NIGHT (2.19.0-dev.4): „22:00-06:00“, i = 0 od / 1 do
    nightPart(v, i) { return String(v || '22:00-06:00').split('-')[i] || ''; },
    nightLabel(v) { return 'NIGHT (' + this.nightPart(v, 0) + '–' + this.nightPart(v, 1) + ' Full)'; },
    setNight(w, v) {
      w.night_hours = v;
      this.saveWorkerPolicy(w);
    },
    // Část Procesor na kartě workeru (2.14): výrobce procesoru jako neutrální štítek, model bez jména výrobce
    cpuVendor(w) {
      const m = String(w?.telemetry?.diag?.cpu_model || '');
      if (/\bintel\b/i.test(m)) return 'Intel';
      if (/\b(amd|ryzen|epyc|threadripper|athlon)\b/i.test(m)) return 'AMD';
      if (this.workerArch(w) === 'arm64' || /\b(cortex|neoverse|arm)\b/i.test(m)) return 'ARM';
      return '';
    },
    // Manager zná procesor workeru (živé hlášení nebo poslední známé, 2.15.0-dev.21); bez něj by výběr jader počítal s 8 vlákny
    workerCpuKnown(w) {
      const t = w?.telemetry || {};
      return Boolean(t.diag?.cpu_topology?.total_threads || t.cores_total || t.cores);
    },
    workerCpuShort(w) {
      if (!this.workerCpuKnown(w) && !w?.telemetry?.diag?.cpu_model) return this.t('wrk_cpu_unknown');
      const m = String(w?.telemetry?.diag?.cpu_model || '').replace(/\((R|TM)\)/gi, ' ').replace(/\b\d+(th|st|nd|rd) Gen\b/i, ' ')
        .replace(/\b(Intel|AMD)\b/gi, ' ').replace(/\b\d+-Core\b/i, ' ').replace(/\bProcessor\b/i, ' ').replace(/\bCPU\b/g, ' ')
        .replace(/\s+/g, ' ').trim();
      const thr = this.getWorkerCpuTopology(w).total_threads;
      return m ? `${m} · ${this.t('wrk_threads_n', thr)}` : this.t('wrk_threads_n', thr);
    },
    // Logo výrobce do štítku, jen když je v SVG_ICONS vložené ('brand-intel' …); jinak '' a štítek ukáže jen název
    // Ořízne se na obrys a kreslí v pevné výšce, šířka podle tvaru: nápis (Intel, AMD, Arm) 12 px, značka (oko NVIDIA) 15 px.
    brandIco(vendor) {
      const v = String(vendor || '').toLowerCase();
      const k = 'brand-' + v;
      if (!SVG_ICONS[k]) return '';
      const b = brandLogoBox(k) || { x: 0, y: 0, w: 24, h: 24 };
      const pad = 0.25;
      const vw = b.w + 2 * pad, vh = b.h + 2 * pad;
      const hPx = b.w / b.h >= 2 ? 12 : 15;
      const wPx = Math.max(hPx, Math.round(hPx * vw / vh));
      const name = HB_ENC_DEVICE_LABELS[v] || (v === 'arm' ? 'Arm' : String(vendor || ''));
      const vb = [b.x - pad, b.y - pad, vw, vh].map(n => +n.toFixed(2)).join(' ');
      // <title> v SVG (2.16.0-dev.13): popisek ukáže i najetí přímo na logo (u NVIDIA se dřív neukazoval, bod 8.45)
      return `<svg role="img" aria-label="${name}" style="height:${hPx}px;width:${wPx}px" fill="none" stroke="currentColor" stroke-width="2" viewBox="${vb}"><title>${name}</title>${SVG_ICONS[k]}</svg>`;
    },
    // Logo je nápis (Intel, AMD, Arm) → štítek ukáže jen logo; u značky (NVIDIA) zůstane i název
    brandIsWordmark(vendor) {
      const k = 'brand-' + String(vendor || '').toLowerCase();
      if (!SVG_ICONS[k]) return false;
      const b = brandLogoBox(k);
      return !!b && b.w / b.h >= 2;
    },
    // Grafika: název karty bez jména výrobce (výrobce ukazuje štítek vedle)
    gpuModelShort(g) {
      const strip = (n) => String(n || '').replace(/\((R|TM)\)/gi, ' ').replace(/^\s*(NVIDIA|Intel|AMD)\b/i, ' ').replace(/\s+/g, ' ').trim();
      const names = (g?.names || []).map(strip).filter(Boolean);
      return names.length ? names.join(' + ') : (g?.name || '');
    },
    async applyWorkerCpuPreset(w, preset) {
      if (!w) return;
      const t = this.getWorkerCpuTopology(w);
      let next = [];
      if (preset === 'p_only' && t.p_core_indices.length > 0) next = [...t.p_core_indices];
      else if (preset === 'e_only' && t.e_core_indices.length > 0) next = [...t.e_core_indices];
      else if (preset === 'no_smt' && t.no_smt_indices.length > 0) next = [...t.no_smt_indices];
      else next = Array.from({ length: t.total_threads }, (_, i) => i);
      w.custom_cores = next;
      w.power_mode = 'CUSTOM';
      this.expandedCustomCpu[w.worker_name] = true;
      await this.saveWorkerPolicy(w);
    },
    async toggleWorkerCustomCore(w, idx) {
      if (!w) return;
      const cur = new Set(this.getWorkerCustomCoresList(w));
      if (cur.has(idx)) {
        if (cur.size <= 1) return;
        cur.delete(idx);
      } else {
        cur.add(idx);
      }
      w.custom_cores = Array.from(cur).sort((a, b) => a - b);
      w.power_mode = 'CUSTOM';
      this.expandedCustomCpu[w.worker_name] = true;
      await this.saveWorkerPolicy(w);
    },
    workerSvcText(w) {
      const sv = (w && w.svc) || {};
      if (!w || !w.is_online) return '';
      if (sv.task && sv.n > 1) return this.t('wrk_svc_now_n', sv.n);           // víc úloh najednou (2.16.0-dev.19)
      if (sv.task) return this.t({ frames: 'wrk_svc_now_frames', bench: 'wrk_svc_now_bench', grain: 'wrk_svc_now_grain', roles: 'wrk_svc_now_roles', try: 'wrk_svc_now_try', clip: 'wrk_svc_now_clip' }[sv.kind] || 'wrk_svc_now');
      if (sv.ok && sv.why) return this.t('wrk_svc_why_' + sv.why);   // jiná verze HandBrake: jen náhledy (2.16.0-dev.7)
      if (sv.ok) return this.t('wrk_svc_ready');
      if (sv.why === 'relay' && w.storage === 'wait') return this.t('wrk_svc_why_noaccess');   // zadané složky nevidí
      return sv.why ? this.t('wrk_svc_why_' + sv.why) : '';
    },
    // Krátký test rychlosti a doporučené nastavení (2.19.0-dev.6, worker_tune.py): věta a tlačítka pod nastavením procesoru
    tuneLine(w) {
      const k = (w && w.tune) || {}, b = (act, t, pri = false) => ({ act, t: this.t(t), pri });
      if (k.st === 'wait') return { text: this.t(k.auto ? 'tune_wait_new' : 'tune_wait'), cls: 'text-sky-300', btns: [k.auto ? b('own', 'tune_own') : b('cancel', 'tune_cancel')] };
      if (k.st === 'run') return { text: this.t(k.auto ? 'tune_run_new' : 'tune_run', Math.round(100 * (k.frac || 0))), cls: 'text-sky-300', btns: [k.auto ? b('own', 'tune_own') : b('cancel', 'tune_cancel')] };
      const err = k.err ? this.t('tune_err', this.t('tune_err_' + (['no_space', 'slow', 'gone'].includes(k.err) ? k.err : 'other'))) : '';
      if (k.st !== 'done') return k.can || err ? { text: err || this.t('tune_none'), cls: err ? 'text-amber-300' : 'text-slate-400', btns: k.can ? [b('test', err ? 'tune_again' : 'tune_btn')] : [] } : null;
      const num = (x) => String(x).replace('.', this.uiLang === 'cs' ? ',' : '.'), r = k.rec;
      const why = r.capability === 'all' ? '' : (r.no4 === 'ram' ? this.t('tune_no4_ram') : this.t('tune_no4_slow', Math.round(r.h4)));
      const text = [err || this.t('tune_done', new Date(k.ts * 1000).toLocaleDateString(this.uiLang === 'en' ? 'en-GB' : 'cs-CZ', { day: 'numeric', month: 'numeric' }), num(k.fps >= 10 ? Math.round(k.fps) : k.fps)),
        k.gain4 != null && r.n === 4 ? this.t('tune_gain4', k.gain4) : k.gain3 != null && r.n === 3 ? this.t('tune_gain3', k.gain3) : (k.gain == null ? '' : (k.gain >= 3 ? this.t('tune_gain', k.gain) : this.t('tune_gain0'))),
        k.asm == null ? '' : (k.asm_on ? this.t('tune_asm_on', num(k.asm >= 10 ? Math.round(k.asm) : k.asm)) : this.t('tune_asm_off')),
        k.same ? '' : why,
        k.more && !k.hw ? this.t('tune_more') : '', k.hw ? this.t('tune_hw') : (k.same ? this.t('tune_same') : this.t('tune_rec', r.max_slots, this.t(r.capability === 'all' ? 'wrk_res_all' : 'wrk_res_1080p'))
          + ((k.gpu || []).length ? ' ' + this.t('tune_rec_gpu', k.gpu.map(g => `${HB_ENC_DEVICE_LABELS[g.v] || g.v} ${g.n}`).join(', ')) : ''))];
      return { text: text.filter(Boolean).join(' '), cls: k.hw || err ? 'text-amber-300' : (k.same ? 'text-slate-400' : 'text-slate-200'),
        btns: [...(k.same || k.hw ? [] : [b('apply', 'tune_apply', true)]), ...(k.can ? [b('test', 'tune_again', Boolean(k.hw || k.more))] : [])] };
    },
    // … a u každé grafiky, kolik převodů naráz se na ní vyplatí
    tuneGpuLine(w, dev) {
      const k = (w && w.tune) || {}, g = k.st === 'done' ? (k.gpu || []).find(x => x.v === dev) : null;
      return g ? { text: this.t('tune_gpu_' + g.n, ...['1', '2', '3'].map(n => Math.round(g.fps[n] || 0))), same: this.gpuSlotsFor(w, dev) === g.n } : null;
    },
    async tuneAct(w, act) {
      const r = await this.apiFetch(`/api/v2/workers/${encodeURIComponent(w.worker_name)}/tune`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ act }) });
      if (!r || !r.ok) this.toast(this.t('toast_action_failed'), 'error');
      this.fetchState(true);
    },
    async saveWorkerPolicy(w, extra = null) {
      const defSlots = this.defaultSlotsForCap(w.capability);
      w.max_slots = Math.max(1, Math.min(16, parseInt(w.max_slots || defSlots, 10) || defSlots));
      this.workerCapPrev[w.worker_name] = w.capability || 'all';
      if (w.power_mode === 'CUSTOM') {
        this.expandedCustomCpu[w.worker_name] = true;
        if (!Array.isArray(w.custom_cores) || w.custom_cores.length === 0) {
          w.custom_cores = this.getWorkerCustomCoresList(w);
        }
      }
      this.pausePollingUntil = Date.now() + 1500;
      const r = await this.apiFetch(`/api/v2/workers/${encodeURIComponent(w.worker_name)}/policy`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          max_slots: w.max_slots,
          capability: w.capability,
          allow_4k: w.capability !== '1080p' && w.capability !== 'sd',
          staging_mode: w.staging_mode,
          power_mode: w.power_mode,
          night_hours: w.night_hours || undefined,
          custom_cores: Array.isArray(w.custom_cores) ? w.custom_cores : undefined,
          prioritize_4k: w.prioritize_4k,
          use_local_temp: w.use_local_temp,
          svc_help: w.svc_help || 'busy',
          svc_paused: Boolean(w.svc_paused),
          gpu_slots: (w.gpu_slots === undefined || w.gpu_slots === null || w.gpu_slots === '') ? undefined : Math.max(0, Math.min(4, parseInt(w.gpu_slots, 10) || 0)),
          is_enabled: w.is_enabled,
          ...(extra || {})
        })
      });
      this.pausePollingUntil = 0;
      if (!r || !r.ok) {
        this.toast(`${w.worker_name}: ${this.t('toast_settings_save_failed')}`, 'error');
        this.fetchState(true);
        return;
      }
      const d = await r.json().catch(() => ({}));
      if (d.smart_premux !== undefined && this.state.settings) this.state.settings.smart_premux = d.smart_premux;
      if (d.policy) Object.assign(w, d.policy);           // Manager mohl sloty / 4K srovnat (4K = 4 sloty)
      if (d.note) {
        this.slotsFlash = { ...this.slotsFlash, [w.worker_name]: true };
        setTimeout(() => { this.slotsFlash = { ...this.slotsFlash, [w.worker_name]: false }; }, 2600);
        if (d.note === '4k_alone') this.toast(`${w.worker_name}: ${this.t('sq_toast_4k_alone', w.max_slots)}`);
        else this.toast(`${w.worker_name}: ${this.t(d.note === 'slots_up_4' ? 'toast_slots_up_4' : 'toast_slots_4k_off')}`, 'warn');
        return;
      }
      this.toast(`${w.worker_name}: ${this.t('toast_worker_saved')}`);
    },
    // Schopnosti Windows PC hlášené workerem (od dev.38): podle nich se šednou volby, které na tomto PC nemohou fungovat.
    winCaps(w) {
      const c = w?.windows_settings?.caps;
      return (c && typeof c === 'object') ? c : {};
    },
    winCapBlocked(w, what) {
      const c = this.winCaps(w);
      if (what === 'wake') return c.wake_timers === 'disabled' || c.wake_timers === 'important_only';
      if (what === 'before_login') return c.can_elevate === false;
      return false;
    },
    // W3: výsledek kontroly práv Windows workeru při startu (caps.priv) jako jeden řádek
    winPrivSummary(w) {
      const p = this.winCaps(w).priv;
      if (!p || typeof p !== 'object') return '';
      const v = (x) => (x === 'ok' ? 'OK' : (x === 'unsupported' ? this.t('w_priv_unsupported') : this.t('w_priv_fail')));
      const tk = { ok: 'w_priv_task_ok', legacy: 'w_priv_task_legacy', none: 'w_priv_task_none' }[p.task] || 'w_priv_task_unknown';
      return this.t('w_priv_selftest', this.t(p.admin ? 'w_priv_yes' : 'w_priv_no'), v(p.priority), v(p.affinity), v(p.wake_timer), v(p.keep_awake), this.t(tk));
    },
    // Stav naplánované úlohy před přihlášením (C+): UAC na PC, chybějící nebo stará úloha → hláška + tlačítko opravy
    winAutostartAlert(w) {
      if (!w || w.is_windows !== true) return null;
      const c = this.winCaps(w);
      const ws = w.windows_settings || {};
      const mode = ws.autostart_mode || 'after_login';
      const st = String(c.autostart_status || '').toLowerCase();
      const task = String(c.autostart_task || c.priv?.task || '').toLowerCase();
      const name = w.worker_name || '';
      const canElev = !this.winCapBlocked(w, 'before_login');
      const repairBtn = this.t(mode === 'before_login' ? 'w_autostart_repair_btn' : 'w_autostart_remove_btn');
      if (st === 'uac_pending') {
        return { level: 'info', text: this.t('wrk_autostart_uac_pending', name), canRepair: false, repairLabel: '' };
      }
      if (st === 'uac_cancelled') {
        return { level: 'warn', text: this.t('wrk_autostart_uac_cancelled', name), canRepair: canElev, repairLabel: repairBtn };
      }
      if (st === 'uac_no_desktop') {
        return { level: 'warn', text: this.t('wrk_autostart_uac_no_desktop', name), canRepair: false, repairLabel: '' };
      }
      if (st === 'no_admin') {
        return { level: 'err', text: this.t('wrk_cap_before_login_no_admin'), canRepair: false, repairLabel: '' };
      }
      if (st === 'failed' || (!st && c.autostart_error)) {
        return { level: 'err', text: this.t('wrk_cap_autostart_failed', c.autostart_error || '?'), canRepair: canElev, repairLabel: repairBtn };
      }
      if (mode === 'before_login' && task === 'none') {
        return { level: 'warn', text: this.t('wrk_autostart_task_missing'), canRepair: canElev, repairLabel: this.t('w_autostart_repair_btn') };
      }
      if (mode === 'before_login' && task === 'legacy') {
        return { level: 'warn', text: this.t('wrk_autostart_task_legacy'), canRepair: canElev, repairLabel: this.t('w_autostart_repair_btn') };
      }
      if (mode !== 'before_login' && (task === 'ok' || task === 'legacy')) {
        return { level: 'warn', text: this.t('wrk_autostart_task_leftover'), canRepair: canElev, repairLabel: this.t('w_autostart_remove_btn') };
      }
      return null;
    },
    winCapNotes(w) {
      const c = this.winCaps(w);
      const out = [];
      if (c.wake_timers === 'disabled' || c.wake_timers === 'important_only') out.push({ level: 'block', text: this.t('wrk_cap_wake_disabled') });
      if (c.modern_standby) out.push({ level: 'info', text: this.t('wrk_cap_modern_standby') });
      if (c.has_battery && c.on_ac === false) out.push({ level: 'info', text: this.t('wrk_cap_on_battery') });
      return out;
    },
    linuxCapNotes(w) {
      // co Linux kontejner neumí (hlásí worker v diag.linux_caps) → vysvětlení, co nastavit
      const c = w?.telemetry?.diag?.linux_caps;
      if (!c || w?.is_windows !== false) return [];
      const out = [];
      if (c.docker_sock === 'missing') out.push({ level: 'block', text: this.t('wrk_cap_lx_no_sock') });
      else if (c.docker_sock === 'stale') out.push({ level: 'block', text: this.t(['always', 'unless-stopped', 'on-failure'].includes(c.restart_policy) ? 'wrk_cap_lx_sock_stale' : 'wrk_cap_lx_sock_stale_manual') });
      if (c.restart_policy === 'no') out.push({ level: 'info', text: this.t('wrk_cap_lx_no_restart') });
      if (c.cpus_host && c.cpus_allowed && c.cpus_allowed < c.cpus_host) out.push({ level: 'info', text: this.t('wrk_cap_lx_cpuset', c.cpus_allowed, c.cpus_host) });
      return out;
    },
    getWorkerWinDraft(w) {
      if (!w || !w.worker_name) {
        return { autostart_mode: 'after_login', smb_server: '', smb_user: '', smb_pass: '', desktop_shortcut: true, start_menu_shortcut: true, tray_minimize: true, sleep_prevention_mode: 'encoding', skip_tray_prompt: false, wake_check: true };
      }
      if (!this.workerWinDrafts[w.worker_name]) {
        const ws = w.windows_settings || {};
        const s = this.state.settings || {};
        this.workerWinDrafts[w.worker_name] = {
          // DOČASNĚ VYPNUTO (2.12.3): „před přihlášením“ (úloha Windows S4U) – chyba Windows při ní maže uživatelům uložená hesla
          // (odhlášené aplikace, nefunkční síťové disky). Starý stav workeru se ukáže jako „po přihlášení“. Viz CHANGELOG 2.12.3.
          autostart_mode: (ws.autostart_mode === 'before_login' ? 'after_login' : ws.autostart_mode) || 'after_login',
          smb_server: ws.smb_server || '',
          smb_user: ws.smb_user || s.smb_username || '',
          smb_pass: ws.smb_pass || s.smb_password || '',
          desktop_shortcut: ws.desktop_shortcut !== false,
          start_menu_shortcut: ws.start_menu_shortcut !== false,
          tray_minimize: ws.tray_minimize !== false,
          sleep_prevention_mode: ws.sleep_prevention_mode || 'encoding',
          skip_tray_prompt: Boolean(ws.skip_tray_prompt),
          wake_check: ws.wake_check !== false
        };
      }
      return this.workerWinDrafts[w.worker_name];
    },
    toggleWorkerWinSettings(w) {
      if (!w || !w.worker_name) return;
      const nextOpen = !this.expandedWinSettings[w.worker_name];
      if (nextOpen) {
        const ws = w.windows_settings || {};
        const s = this.state.settings || {};
        this.workerWinDrafts[w.worker_name] = {
          // DOČASNĚ VYPNUTO (2.12.3): „před přihlášením“ (úloha Windows S4U) – chyba Windows při ní maže uživatelům uložená hesla
          // (odhlášené aplikace, nefunkční síťové disky). Starý stav workeru se ukáže jako „po přihlášení“. Viz CHANGELOG 2.12.3.
          autostart_mode: (ws.autostart_mode === 'before_login' ? 'after_login' : ws.autostart_mode) || 'after_login',
          smb_server: ws.smb_server || '',
          smb_user: ws.smb_user || s.smb_username || '',
          smb_pass: ws.smb_pass || s.smb_password || '',
          desktop_shortcut: ws.desktop_shortcut !== false,
          start_menu_shortcut: ws.start_menu_shortcut !== false,
          tray_minimize: ws.tray_minimize !== false,
          sleep_prevention_mode: ws.sleep_prevention_mode || 'encoding',
          skip_tray_prompt: Boolean(ws.skip_tray_prompt),
          wake_check: ws.wake_check !== false
        };
      }
      this.expandedWinSettings[w.worker_name] = nextOpen;
    },
    async saveWorkerWindowsSettings(w) {
      if (!w || !w.worker_name) return;
      const draft = this.getWorkerWinDraft(w);
      this.pausePollingUntil = Date.now() + 1500;
      const r = await this.apiFetch(`/api/v2/workers/${encodeURIComponent(w.worker_name)}/windows_settings`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          autostart_mode: draft.autostart_mode || 'after_login',
          smb_server: (draft.smb_server || '').trim(),
          smb_user: (draft.smb_user || '').trim(),
          smb_pass: draft.smb_pass || '',
          desktop_shortcut: Boolean(draft.desktop_shortcut),
          start_menu_shortcut: Boolean(draft.start_menu_shortcut),
          tray_minimize: Boolean(draft.tray_minimize),
          sleep_prevention_mode: draft.sleep_prevention_mode || 'encoding',
          skip_tray_prompt: Boolean(draft.skip_tray_prompt),
          wake_check: draft.wake_check !== false
        })
      });
      this.pausePollingUntil = 0;
      if (r.ok) {
        const d = await r.json().catch(() => ({}));
        if (d.windows_settings) {
          w.windows_settings = d.windows_settings;
        }
        this.toast(this.t('toast_win_settings_queued', w.worker_name));
        this.fetchState(true);
      }
    },
    async repairWorkerAutostartTask(w) {
      if (!w || !w.worker_name || !w.is_online) return;
      const draft = this.getWorkerWinDraft(w);
      const ws = w.windows_settings || {};
      this.pausePollingUntil = Date.now() + 1500;
      const r = await this.apiFetch(`/api/v2/workers/${encodeURIComponent(w.worker_name)}/windows_settings`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          // DOČASNĚ VYPNUTO (2.12.3): oprava úlohy už nikdy nepošle „před přihlášením“ (úloha S4U maže uživatelům uložená hesla). Viz CHANGELOG 2.12.3.
          autostart_mode: ((ws.autostart_mode === 'before_login' ? 'after_login' : ws.autostart_mode) || draft.autostart_mode || 'after_login'),
          smb_server: (draft.smb_server || ws.smb_server || '').trim(),
          smb_user: (draft.smb_user || ws.smb_user || '').trim(),
          smb_pass: draft.smb_pass || ws.smb_pass || '',
          desktop_shortcut: draft.desktop_shortcut !== false,
          start_menu_shortcut: draft.start_menu_shortcut !== false,
          tray_minimize: draft.tray_minimize !== false,
          sleep_prevention_mode: draft.sleep_prevention_mode || ws.sleep_prevention_mode || 'encoding',
          skip_tray_prompt: Boolean(draft.skip_tray_prompt),
          wake_check: draft.wake_check !== false,
          force_task_repair: true
        })
      });
      this.pausePollingUntil = 0;
      if (r.ok) {
        const d = await r.json().catch(() => ({}));
        if (d.windows_settings) {
          w.windows_settings = d.windows_settings;
        }
        this.toast(this.t('toast_win_task_repair_sent', w.worker_name));
        this.fetchState(true);
      }
    },
    triggerHistoryDelete(jid) {
      if (this.requireTwoClickConfirm && !this.confirmingHistoryDelMap[jid]) {
        this.confirmingHistoryDelMap = { ...this.confirmingHistoryDelMap, [jid]: true };
        if (this._histDelTimers[jid]) clearTimeout(this._histDelTimers[jid]);
        this._histDelTimers[jid] = setTimeout(() => {
          const next = { ...this.confirmingHistoryDelMap };
          delete next[jid];
          this.confirmingHistoryDelMap = next;
        }, 3500);
        return;
      }
      const next = { ...this.confirmingHistoryDelMap };
      delete next[jid];
      this.confirmingHistoryDelMap = next;
      if (this._histDelTimers[jid]) { clearTimeout(this._histDelTimers[jid]); delete this._histDelTimers[jid]; }
      return this.historyJobAction(jid, 'delete');
    },
    async triggerDeleteSelectedHistory() {
      if (!this.selectedHistoryIds.length) return;
      if (this.requireTwoClickConfirm && !this.confirmingHistoryDelSel) {
        this.confirmingHistoryDelSel = true;
        if (this._histDelSelTimer) clearTimeout(this._histDelSelTimer);
        this._histDelSelTimer = setTimeout(() => { this.confirmingHistoryDelSel = false; }, 4000);
        return;
      }
      this.confirmingHistoryDelSel = false;
      if (this._histDelSelTimer) { clearTimeout(this._histDelSelTimer); this._histDelSelTimer = null; }
      return this.deleteSelectedHistory();
    },
    async historyJobAction(jid, act) {
      const r = await this.apiFetch('/api/v2/jobs/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ job_ids: [jid], action: act }) });
      if (!r || !r.ok) {
        this.toast(this.t('toast_action_failed'), 'error');
        return;
      }
      this.fetchHistory(); this.fetchState(true);
      if (act === 'requeue') {
        this.toast(this.t('toast_job_requeued', jid));
      }
    },
    toggleAllHistory(ev) { this.selectedHistoryIds = ev.target.checked ? this.paginatedHistory.map(h => h.id) : []; },
    async requeueSelectedHistory() {
      if (!this.selectedHistoryIds.length) return;
      const r = await this.apiFetch('/api/v2/jobs/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ job_ids: this.selectedHistoryIds, action: 'requeue' }) });
      if (!r || !r.ok) {
        this.toast(this.t('toast_action_failed'), 'error');
        return;
      }
      this.toast(this.t('toast_requeued_many_fmt', this.selectedHistoryIds.length));
      this.selectedHistoryIds = []; this.fetchHistory(); this.fetchState(true);
    },
    async deleteSelectedHistory() {
      if (!this.selectedHistoryIds.length) return;
      const r = await this.apiFetch('/api/v2/jobs/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ job_ids: this.selectedHistoryIds, action: 'delete' }) });
      if (!r || !r.ok) {
        this.toast(this.t('toast_action_failed'), 'error');
        return;
      }
      this.selectedHistoryIds = []; this.fetchHistory(); this.fetchState(true);
    },
    // + ve Frontě a tlačítka v prázdné frontě (2.20.0-dev.20): výběr filmů v Přípravě, nebo soubor .json z HandBrake
    queueAdd(what) {
      this.closeMoreActions();
      if (what === 'json') { this.$refs.queueFile.click(); return; }
      this.switchTab('prep');
      this.prepOpenPicker();
    },
    async uploadQueueFile(ev) {
      const files = Array.from(ev.target.files || []);
      if (!files.length) return;
      await this.importQueueFiles(files);
      ev.target.value = '';
    },
    copyPath(txt, lbl, msg) {
      if (!txt) return;
      if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(txt);
      else {
        const el = document.createElement('textarea'); el.value = txt; el.style.position = 'fixed'; el.style.opacity = '0';
        document.body.appendChild(el); el.select(); document.execCommand('copy'); document.body.removeChild(el);
      }
      this.toast(msg || this.t('toast_copied_fmt', lbl, txt));
    },
    copyWithFeedback(txt, key, lbl) {
      if (!txt) return;
      this.copyPath(txt, lbl);
      this.copiedKey = key;
      if (this._copiedTimer) clearTimeout(this._copiedTimer);
      this._copiedTimer = setTimeout(() => {
        if (this.copiedKey === key) this.copiedKey = '';
      }, 2200);
    },
    formatBytes(b) {
      const n = Number(b || 0);
      if (n <= 0) return '0.0 GB';
      const tb = n / Math.pow(1024, 4), gb = n / Math.pow(1024, 3);
      if (tb >= 1.0) return tb.toFixed(2) + ' TB';
      if (gb >= 1.0) return gb.toFixed(1) + ' GB';
      const mb = n / Math.pow(1024, 2);                       // malé soubory v MB (2.16.0-dev.18, P17 – dřív „0.0 GB“)
      return (mb >= 10 ? String(Math.round(mb)) : mb.toFixed(1)) + ' MB';
    },
    formatSecondsHM(sec) {
      const s = Math.max(0, Math.round(Number(sec || 0)));
      const h = Math.floor(s / 3600); const m = Math.floor((s % 3600) / 60);
      if (s > 0 && h === 0 && m === 0) return '01m';
      return h > 0 ? `${String(h).padStart(2, '0')}h ${String(m).padStart(2, '0')}m` : `${String(m).padStart(2, '0')}m`;
    },
    formatSecondsHMS(sec) {
      const s = Math.max(0, Math.round(Number(sec || 0)));
      const h = Math.floor(s / 3600); const m = Math.floor((s % 3600) / 60); const r = s % 60;
      return `${String(h).padStart(2, '0')}h${String(m).padStart(2, '0')}m${String(r).padStart(2, '0')}s`;
    },
    dupTip(job) {
      // vysvětlení štítku „Možná duplicita“ (shoda zdroje + parametrů s dokončenou úlohou / jinou úlohou ve frontě)
      const parts = [];
      const h = job.dup_done;
      if (h) {
        const d = h.completed_at ? new Date(h.completed_at) : null;
        const when = d && !isNaN(d.getTime()) ? d.toLocaleString(this.uiLang === 'cs' ? 'cs-CZ' : 'en-US', { day: 'numeric', month: 'numeric', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '?';
        parts.push(this.t('dup_tip_done', h.id, when, h.worker || '?', h.dest || '?'));
      }
      if (job.dup_queue && job.dup_queue.length) parts.push(this.t('dup_tip_queue', job.dup_queue.map(x => 'ID:' + x).join(', ')));
      parts.push(this.t('dup_tip_hint'));
      return parts.join('\n\n');
    },
    formatDateTime(iso) {
      if (!iso) return '-';
      const d = new Date(iso);
      return isNaN(d.getTime()) ? iso : d.toLocaleString(this.uiLang === 'cs' ? 'cs-CZ' : 'en-US', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
    },
    savingsBadgeText(srcV, outV) {
      if (!srcV || srcV <= 0) return '';
      const diff = 100.0 - ((outV / srcV) * 100.0);
      return diff >= 0 ? `-${diff.toFixed(1)} %` : `+${Math.abs(diff).toFixed(1)} %`;
    },
    linuxWorkerSlug(name) {
      return String(name || 'Linux-Worker-1').trim().toLowerCase().replace(/[^a-z0-9_-]/g, '-') || 'linux-worker-1';
    },
    linuxAutoDataDir(name) {
      return `/opt/hb_worker/${this.linuxWorkerSlug(name)}`;
    },
    linuxWorkerTempDir(dir, name) {
      // every worker needs its own Temp: an idle worker removes job folders it does not know (also those of another worker)
      const base = String(dir || '').trim().replace(/\/+$/, '') || '/mnt/nvme/hb_temp';
      const slug = this.linuxWorkerSlug(name);
      return base.split('/').pop() === slug ? base : `${base}/${slug}`;
    },
    isLinuxAutoDataDir(dir, name) {
      const d = String(dir || '').trim();
      return !d || d === '/opt/hb_worker/data' || d === this.linuxAutoDataDir(name);
    },
    setLinuxDeployMode(mode) {
      const m = this.addWorkerModal;
      m.linDeployMode = ['portainer', 'compose', 'cli'].includes(mode) ? mode : 'portainer';
      const cur = (m.linDataDir || '').trim();
      const auto = this.isLinuxAutoDataDir(cur, m.linWorkerName);
      if (m.linDeployMode === 'compose') {
        if (auto) m.linDataDir = './data';
      } else if (auto || cur === './data' || cur === '.') {
        m.linDataDir = this.linuxAutoDataDir(m.linWorkerName);
      }
    },
    openAddWorkerModal() {
      const s = this.state.settings || {};
      this.ensureDlToken();
      this.addWorkerModal.managerUrl = window.location.origin;
      this.addWorkerModal.winInputsDir = s.win_default_inputs_dir || '';
      this.addWorkerModal.winOutputsDir = s.win_default_outputs_dir || '';
      this.addWorkerModal.winUseCustomTemp = false;
      this.addWorkerModal.smbUsername = s.smb_username || '';
      this.addWorkerModal.smbPassword = s.smb_password || '';
      this.addWorkerModal.smbTestResult = null;
      this.addWorkerModal.linDeployMode = ['portainer', 'compose', 'cli'].includes(this.addWorkerModal.linDeployMode) ? this.addWorkerModal.linDeployMode : 'portainer';
      if (this.addWorkerModal.linDeployMode === 'compose') {
        this.addWorkerModal.linDataDir = this.isLinuxAutoDataDir(this.addWorkerModal.linDataDir, this.addWorkerModal.linWorkerName) ? './data' : this.addWorkerModal.linDataDir;
      } else {
        const curD = (this.addWorkerModal.linDataDir || '').trim();
        this.addWorkerModal.linDataDir = (this.isLinuxAutoDataDir(curD, this.addWorkerModal.linWorkerName) || curD === './data')
          ? this.linuxAutoDataDir(this.addWorkerModal.linWorkerName) : curD;
      }
      this.addWorkerModal.linInputsDir = s.linux_default_inputs_dir || '/mnt/nas/inputs';
      this.addWorkerModal.linOutputsDir = s.linux_default_outputs_dir || '/mnt/nas/outputs';
      this.addWorkerModal.linUseCustomTemp = false;
      this.addWorkerModal.linTempDir = s.linux_default_temp_dir || '/mnt/nvme/hb_temp';
      this.addWorkerModal.linGpus = [];             // grafika se volí pro každý počítač zvlášť
      this.addWorkerModal.linGpuPerfmon = false;
      this.addWorkerModal.open = true;
      this.pushModalHistory();
    },
    async testAndSaveSmbPaths(mode = 'windows') {
      const m = this.addWorkerModal;
      m.isTestingSmb = true;
      m.smbTestResult = null;
      try {
        const payload = {
          win_default_inputs_dir: (m.winInputsDir || '').trim(),
          win_default_outputs_dir: (m.winOutputsDir || '').trim(),
          smb_username: (m.smbUsername || '').trim(),
          smb_password: m.smbPassword || '',
          linux_default_inputs_dir: (m.linInputsDir || '').trim(),
          linux_default_outputs_dir: (m.linOutputsDir || '').trim(),
          linux_default_temp_dir: (m.linTempDir || '').trim()
        };
        const r = await this.apiFetch('/api/v2/settings/test_smb_and_save', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
        if (r.ok) {
          const d = await r.json().catch(() => ({}));
          const inRes = mode === 'linux' ? d.lin_in : d.win_in;
          const outRes = mode === 'linux' ? d.lin_out : d.win_out;
          const allOk = Boolean((!inRes || inRes.ok) && (!outRes || outRes.ok));
          const icon = (x) => (!x ? '•' : (x.skipped ? 'ℹ' : (x.ok ? '✓' : '✗')));
          m.smbTestResult = {
            ok: allOk,
            msg: `${icon(inRes)} Inputs: ${inRes?.detail || '-'}  |  ${icon(outRes)} Outputs: ${outRes?.detail || '-'}`
          };
          this.toast(allOk ? this.t('toast_smb_test_ok') : this.t('toast_smb_test_fail'), allOk ? 'info' : 'warn');
          this.fetchState(true);
        } else {
          m.smbTestResult = { ok: false, msg: this.t('toast_mgr_unreachable') };
        }
      } catch (e) {
        m.smbTestResult = { ok: false, msg: String(e) };
      } finally {
        m.isTestingSmb = false;
      }
    },
    isValidWorkerName(v) {
      const s = String(v || '').trim();
      return /^[A-Za-z0-9._-]{1,48}$/.test(s);
    },
    normalizeWinSharePath(v) {
      // stejně jako mc / wc.normalize_win_share_path: NAS\Video, //NAS/Video, smb://NAS/Video -> \\NAS\Video; Z:\… a C:\… zůstávají
      let s = String(v || '').replace(/[\u200B-\u200D\uFEFF]/g, '').trim();
      while (s.length >= 2 && s[0] === s[s.length - 1] && (s[0] === '"' || s[0] === "'")) s = s.slice(1, -1).trim();
      if (!s) return '';
      s = s.replace(/^(?:smb|file):/i, '').replace(/\//g, '\\');
      if (/^[A-Za-z]:(\\|$)/.test(s)) return s;
      const rest = s.replace(/^\\+/, '');
      if (s.startsWith('\\\\')) return '\\\\' + rest;
      const parts = rest.split('\\').filter(Boolean);
      if (parts.length >= 2 && /^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(parts[0])) return '\\\\' + rest;
      return s;
    },
    fixWinPath(obj, key) {
      if (!obj) return;
      const n = this.normalizeWinSharePath(obj[key]);
      if (n !== obj[key]) obj[key] = n;
    },
    normalizeWorkerName(v) {
      // diakritika -> bez ní (é->e, ř->r), mezery -> '-', ostatní nepovolené znaky pryč (stejně jako wc.normalize_worker_name)
      const extra = { 'ß': 'ss', 'ø': 'o', 'Ø': 'O', 'ł': 'l', 'Ł': 'L', 'đ': 'd', 'Đ': 'D', 'æ': 'ae', 'Æ': 'AE', 'œ': 'oe', 'Œ': 'OE', 'þ': 'th', 'Þ': 'Th' };
      let s = String(v || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '');
      s = s.replace(/[ßøØłŁđĐæÆœŒþÞ]/g, c => extra[c] || '');
      s = s.replace(/\s+/g, '-').replace(/[^A-Za-z0-9._-]/g, '');
      return s.slice(0, 48);
    },
    async downloadWindowsWorkerZip() {
      const m = this.addWorkerModal;
      if (!this.isValidWorkerName(m.workerName)) {
        this.toast(this.t('add_wrk_name_invalid'), 'error');
        return;
      }
      await this.ensureDlToken();
      const payload = {
        worker_name: (m.workerName || 'Win-Worker-1').trim(),
        manager_url: (m.managerUrl || window.location.origin).trim(),
        inputs_dir: (m.winInputsDir || '').trim(),
        outputs_dir: (m.winOutputsDir || '').trim(),
        folders_cleared: this.winFoldersCleared,
        temp_dir: m.winUseCustomTemp ? (m.winTempDir || '').trim() : '',
        smb_username: (m.smbUsername || '').trim(),
        smb_password: m.smbPassword || '',
        autostart_mode: m.winAutostartMode || 'after_login',
        lang: this.uiLang || 'en',
        desktop_shortcut: m.winDesktopShortcut !== false,
        start_menu_shortcut: m.winStartMenuShortcut !== false,
        tray_minimize: m.winTray !== false,
        sleep_mode: m.winSleepMode || 'encoding',
        wake_check: m.winWakeCheck !== false,
        include_binaries: !!m.includeBinaries,
        dl: m.dlToken || ''
      };
      // S nástroji: když je Manager ještě nemá (žádný Windows worker v clusteru), stáhne Windows sadu teď (2.15)
      const needWinTools = payload.include_binaries && (this.state.toolset?.platforms?.windows?.state !== 'ok');
      if (needWinTools) {
        this.toast(this.t('toast_ts_pkg_fetching'));
        await this.toolsetPrepareWait('windows', 240000);
      }
      try {
        const r = await this.apiFetch('/api/v2/workers/package/windows', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        }, payload.include_binaries ? 90000 : 20000);
        if (!r.ok) {
          this.toast(this.t('toast_mgr_unreachable'), 'error');
          return;
        }
        if (payload.include_binaries && r.headers.get('x-hb-tools-included') === '0') {
          this.toast(this.t('toast_ts_pkg_without_tools'), 'warn');
        }
        const blob = await r.blob();
        const cd = r.headers.get('content-disposition') || '';
        const match = /filename="([^"]+)"/.exec(cd);
        const fn = match ? match[1] : `HBWorker_${(payload.worker_name || 'Win-Worker').replace(/[^a-zA-Z0-9_-]/g, '_')}.zip`;
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = fn;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        setTimeout(() => URL.revokeObjectURL(url), 10000);
      } catch (e) {
        this.toast(this.t('toast_mgr_unreachable'), 'error');
      }
    },
    // S9 (2.16.0-dev.16, AUD-1.9): nástroje platformy si Manager stáhne předem a web stav sleduje sám – požadavek na
    // balíček pak nečeká minuty (proxy jako Cloudflare dlouhé spojení po 100 s ukončí)
    async toolsetPrepareWait(platform, maxMs) {
      const t0 = Date.now();
      while (Date.now() - t0 < maxMs) {
        let d = null;
        try {
          const r = await this.apiFetch('/api/v2/toolset/prepare', {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ platform })
          }, 20000);
          d = r.ok ? await r.json().catch(() => null) : null;
        } catch (e) { d = null; }
        if (d && (d.ready || d.failed)) return !!d.ready;
        await new Promise(res => setTimeout(res, 3000));
      }
      return false;
    },
    downloadLinuxComposeFile() {
      if (!this.isValidWorkerName(this.addWorkerModal.linWorkerName)) {
        this.toast(this.t('add_wrk_name_invalid'), 'error');
        return;
      }
      const yaml = this.generatedLinuxComposeYaml;
      const blob = new Blob([yaml], { type: 'text/yaml;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `docker-compose-${(this.addWorkerModal.linWorkerName || 'worker').toLowerCase()}.yml`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    },
    showMetricPopover(ev, job, kind = 'video') {
      if (!job || !ev || !ev.currentTarget) return;
      const rect = ev.currentTarget.getBoundingClientRect();
      const rows = [];
      let title = '';
      if (kind === 'video') {
        const dur = Number(job.video_duration_sec || 0);
        const inKbps = Number(job.v_bitrate_in_kbps || 0);
        const outKbps = Number(job.v_bitrate_out_kbps || 0);
        if (dur <= 0 || !this.hasValidInputBitrate(job)) return;
        title = this.t('pop_video_hdr');
        const inBytes = Math.round((inKbps * 1000 * dur) / 8);
        rows.push({
          label: this.t('pop_orig_video'),
          val: `${this.formatBytes(inBytes)} (${this.formatBitrate(inKbps)})`,
          cls: 'text-sky-300 font-bold'
        });
        if (outKbps > 0) {
          const outBytes = Math.round((outKbps * 1000 * dur) / 8);
          const diffSign = outBytes <= inBytes ? '-' : '+';
          const diffStr = `${diffSign}${this.formatBytes(Math.abs(inBytes - outBytes))} (${this.savingsBadgeText(inKbps, outKbps)})`;
          rows.push({
            label: this.t('pop_new_video'),
            val: `${this.formatBytes(outBytes)} (${this.formatBitrate(outKbps)})`,
            cls: 'text-emerald-300 font-bold'
          });
          rows.push({
            label: this.t('pop_video_diff'),
            val: diffStr,
            cls: outBytes <= inBytes ? 'text-emerald-400 font-black' : 'text-rose-400 font-black'
          });
        }
      } else {
        const srcB = Number(job.src_size_bytes || 0);
        const outB = Number(job.out_size_bytes || 0);
        if (srcB <= 104857600 || outB <= 0) return;
        title = this.t('pop_file_hdr');
        const diffSign = outB <= srcB ? '-' : '+';
        const diffStr = `${diffSign}${this.formatBytes(Math.abs(srcB - outB))} (${this.savingsBadgeText(srcB, outB)})`;
        rows.push({
          label: this.t('pop_orig_file'),
          val: this.formatBytes(srcB),
          cls: 'text-slate-200 font-bold'
        });
        rows.push({
          label: this.t('pop_new_file'),
          val: this.formatBytes(outB),
          cls: 'text-emerald-300 font-bold'
        });
        rows.push({
          label: this.t('pop_file_diff'),
          val: diffStr,
          cls: outB <= srcB ? 'text-emerald-400 font-black' : 'text-rose-400 font-black'
        });
      }
      const popW = 310;
      const popH = rows.length > 2 ? 128 : 88;
      let left = rect.left + (rect.width / 2) - (popW / 2);
      left = Math.max(12, Math.min((window.innerWidth || 1280) - popW - 12, left));
      let top = rect.top - popH - 10;
      if (top < 12) {
        top = rect.bottom + 10;
      }
      this.metricPopover = {
        visible: true,
        x: Math.round(left),
        y: Math.round(top),
        kind,
        title,
        rows
      };
    },
    hideMetricPopover() {
      if (this.metricPopover && this.metricPopover.visible) {
        this.metricPopover.visible = false;
      }
    },
    formatNetFallbackReason(job) {
      const raw = String(job?.net_fallback_reason || '').trim();
      if (!raw) return this.t('direct_net_generic_tip');
      try {
        const d = JSON.parse(raw);
        if (d && d.kind === 'staging_space') {
          return this.t('direct_net_staging_tip', d.free_gb ?? '?', d.src_gb ?? '?', d.req_gb ?? '?');
        }
        if (d && d.kind === 'direct_outputs_space') {
          return this.t('direct_net_outputs_tip', d.free_gb ?? '?', d.req_gb ?? '?');
        }
      } catch (_) {}
      return raw;
    },
    showNetFallbackTip(ev, job) {
      const el = ev?.currentTarget;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const popW = 320;
      const popH = 92;
      let left = rect.left + (rect.width / 2) - (popW / 2);
      left = Math.max(12, Math.min((window.innerWidth || 1280) - popW - 12, left));
      let top = rect.top - popH - 10;
      if (top < 12) top = rect.bottom + 10;
      this.netFallbackTip = {
        visible: true,
        x: Math.round(left),
        y: Math.round(top),
        text: this.formatNetFallbackReason(job)
      };
    },
    hideNetFallbackTip() {
      if (this.netFallbackTip && this.netFallbackTip.visible) {
        this.netFallbackTip.visible = false;
      }
    },
    hideAllFloatingTips() {
      this.hideWorkerBubbleTip();
      this.hideMetricPopover();
      this.hideNetFallbackTip();
    },
    translateSubsStatus(j) {
      if (j.subs_status === 'FORCED_OK') {
        return this.t('subs_forced_extracted_fmt', j.subs_removed || 1);
      }
      if (j.subs_status === 'CLEANED') {
        return this.t('subs_cleaned_fmt', j.subs_removed || 0);
      }
      if (j.subs_status === 'OK') return this.t('subs_status_ok');
      if (j.subs_status === 'ERROR' || j.subs_status === 'ANALYZE_ERR') return this.t('subs_status_err');
      return '';
    },
    // Vrácení do fronty, které není chyba převodu (worker se odhlásil, pozastavená úloha bez workeru) – neutrální barvou
    jobErrInfo(j) {
      return j?.error_code === 'ERR_WORKER_LEFT' || j?.error_code === 'ERR_PAUSED_GONE' || j?.error_code === 'ERR_HB_OLD' || (j?.error_code === 'ERR_NO_DV' && j?.status !== 'ERROR');
    },
    // Proč je úloha zase ve frontě nebo skončila (2.16.0-dev.28): krátký štítek, celá věta po najetí myší / klepnutí
    // (v detailu úlohy zůstává celá)
    jobErrNote(j) {
      // film s Dolby Vision (2.16.0-dev.28): worker ho neumí zachovat – čeká na jiný; i předem, když ho neumí žádný připojený
      if (j?.error_code === 'ERR_NO_DV' && j.status === 'ERROR') return { t: this.t('q_n_dv_enc'), ico: 'alert', tone: 'rose', tip: this.translateError(j) };
      const on = j?.status === 'WAITING' && (j.error_code === 'ERR_NO_DV' || (!j.error_code && j.plan?.dv)) ? (this.state.workers || []).filter(w => w.is_online && w.is_enabled) : null;
      if (on && (j.error_code === 'ERR_NO_DV' || (on.length && on.every(w => w.no_dv)))) return { t: this.t('q_n_dv'), ico: 'alert', tone: 'amber', tip: this.t(on.some(w => !w.no_dv) ? 'q_n_dv_tip' : 'q_n_dv_tip_none') };
      // úloha s filtrem nebo mixdownem z HandBrake 1.12 (2.17.0-dev.1): čeká na worker s HandBrake 1.12
      const onh = j?.status === 'WAITING' && (j.error_code === 'ERR_HB_OLD' || (!j.error_code && j.hb_min)) ? (this.state.workers || []).filter(w => w.is_online && w.is_enabled) : null;
      if (onh && (j.error_code === 'ERR_HB_OLD' || onh.every(w => !w.hb12))) return { t: this.t('q_n_hb'), ico: 'alert', tone: 'amber', tip: this.t(onh.some(w => w.hb12) ? 'q_n_hb_tip' : 'q_n_hb_tip_none') };
      const full = j && j.error_code ? this.translateError(j) : '';
      if (!full) return null;
      if (this.jobErrInfo(j)) {
        const why = full.replace(/^[^–]*–\s*/, '');
        return { t: this.t('q_n_back'), ico: 'refresh', tone: 'slate', tip: why.charAt(0).toUpperCase() + why.slice(1) };
      }
      const k = { ERR_SOURCE_MISSING: 'src', ERR_NAS_UNREACHABLE: 'nas', ERR_NETWORK_LOST: 'net', ERR_LOST_CONNECTION: 'lost', ERR_ZOMBIE_TIMEOUT: 'zombie', ERR_HELD_OUTPUT_LOST: 'held' }[j.error_code] || 'fail';
      return { t: this.t('q_n_' + k), ico: 'alert', tone: 'rose', tip: full };
    },
    // Převod, který čeká na místo nebo je pozastavený: důvod v popisku stavu
    jobHoldTip(j) {
      const frozen = this.isJobFrozenOrDiskPaused(j);
      if (!frozen && j.status !== 'WAITING_DISK') return null;
      const first = j.frozen_for ? (this.state.queue || []).find(x => x.id === j.frozen_for) : null;
      return { head: frozen ? this.t('frozen_lbl') : this.statusLabel(j.status, j), rows: [], note: j.frozen_for ? this.t('sq_frozen', first ? this.jobTitle(first) : '#' + j.frozen_for) : (j.disk_hold_reason || this.t(frozen ? 'frozen_default_msg' : 'waiting_disk_default_msg')) };
    },
    // Co z úlohy umí jen HandBrake 1.12 (hb_compat.job_needs_hb112) srozumitelně: „BM3D, zvukové filtry, mixdown Quadrophonic“
    hbNeedText(need) {
      const mx = Object.fromEntries(((this.edOpts || {}).mixdowns || []).map(m => [m.key, m.name]));
      const one = (x) => {
        if (x === 'bm3d') return 'BM3D';
        if (x === 'deband') return 'Deband';
        if (x === 'audio_filters') return this.t('ed_audio_filters');
        if (String(x).startsWith('mixdown:')) return 'mixdown ' + ({ '3point0': '3.0', '4point0': '4.0', quad: 'Quadrophonic' }[x.slice(8)] || mx[x.slice(8)] || x.slice(8));
        return String(x).replace('encoder:', '');
      };
      return (need || []).filter(Boolean).map(one).join(', ');
    },
    translateError(j) {
      if (j.error_code === 'ERR_WORKER_LEFT') {
        const [why, ...rest] = String(j.error_detail || '').split('|');
        const known = ['quit', 'shutdown', 'logoff', 'sleep', 'stop', 'uninstall'].includes(why);
        return this.t('err_left_' + (known ? why : 'quit'), (known ? rest.join('|') : j.error_detail) || 'worker');
      }
      if (j.error_code === 'ERR_NO_DV') {
        const [prof, why, w] = String(j.error_detail || '').split('|');
        return this.t(why === 'enc' ? 'err_no_dv_enc' : 'err_no_dv', w || 'worker', prof || '?');
      }
      if (j.error_code === 'ERR_HB_OLD') {
        const [need, ver, w] = String(j.error_detail || '').split('|');
        return this.t('err_hb_old', w || 'worker', ver || '?', this.hbNeedText(String(need || '').split(',')) || '?');
      }
      if (j.error_code === 'ERR_PAUSED_GONE') return this.t('err_paused_gone', j.error_detail || 'worker');
      if (j.error_code === 'ERR_SOURCE_MISSING') return this.t('err_source_missing');
      if (j.error_code === 'ERR_NAS_UNREACHABLE') return this.t('err_nas_unreachable_fmt', j.error_detail || '');
      if (j.error_code === 'ERR_NETWORK_LOST') return this.t('err_network_lost_fmt', j.error_detail || '');
      if (j.error_code === 'ERR_LOST_CONNECTION') return this.t('err_lost_connection');
      if (j.error_code === 'ERR_ZOMBIE_TIMEOUT') return this.t('err_zombie_timeout_fmt', j.error_detail || 'Timeout');
      if (j.error_code === 'ERR_HELD_OUTPUT_LOST') return this.t('err_held_output_lost', j.error_detail || j.worker_name || 'worker');
      if (j.error_code === 'ERR_HB_FAILED') return j.error_detail ? `${this.t('err_failed_prefix')}: ${j.error_detail}` : `HandBrakeCLI failed (${j.attempt_count}/3)`;
      return '';
    },
    statusLabel(st, j = null) {
      if (j && j.turn) return this.t('turn_lbl');            // zdroj je připravený, převod začne po předchozím (2.20.0-dev.21)
      if (st === 'WAITING') return this.t('waiting_lbl');
      if (st === 'WAITING_DISK') return this.t(j && j.held_for_worker ? 'held_worker_lbl' : 'waiting_disk_lbl');
      if (st === 'IN_PROGRESS') return this.t('encoding_lbl');
      if (st === 'STAGING') return this.t('staging_lbl');
      if (st === 'PREMUX') return 'Pre-Mux';
      if (st === 'COPYING') return this.t('saving_lbl');
      if (st === 'PAUSED') return this.t('paused_lbl');
      if (st === 'ERROR') return this.t('errors_lbl');
      if (st === 'CANCELLED') return this.t('cancelled_lbl');
      if (st === 'COMPLETED') return this.t('completed_lbl');
      return st;
    },
    // Přenos souborů (kopie zdroje, Pre-Mux, ukládání) – jedna tyrkysová pro štítek, okraj karty, procenta i pruh (2.19.0-dev.2)
    jobMoving(job) { return Boolean(job) && !job.turn && ['COPYING', 'STAGING', 'PREMUX'].includes(job.status); },
    statusBadgeClass(st, j = null) {
      // hotový film čeká na odhlášený worker: nic se neděje, není to poplach (2.16.0-dev.31)
      if (st === 'WAITING_DISK' && j && j.held_for_worker) return 'bg-transparent text-indigo-200 font-bold border border-indigo-500';
      if (j && j.turn) return 'bg-transparent text-cyan-200 font-bold border border-cyan-500';
      const m = {
        WAITING: 'bg-transparent text-sky-300 font-bold border border-sky-500',
        WAITING_DISK: 'bg-amber-700 text-white font-black border border-amber-500 hb-sync-pulse',
        STAGING: 'bg-cyan-700 text-white font-bold',
        PREMUX: 'bg-cyan-700 text-white font-bold',
        IN_PROGRESS: 'bg-emerald-700 text-white font-bold',
        COPYING: 'bg-cyan-700 text-white font-bold',
        PAUSED: 'bg-amber-900/80 text-amber-100 font-bold border border-amber-500',
        ERROR: 'bg-rose-600 text-white font-black border border-rose-400 shadow-sm shadow-rose-950',
        CANCELLED: 'bg-slate-700 text-slate-300 font-bold',
        COMPLETED: 'bg-emerald-950 text-emerald-200 font-bold border border-emerald-700'
      };
      return m[st] || 'bg-slate-700 text-white font-bold';
    },
    ramPct(t) { return (!t || !t.ram_total_gb) ? 0 : Math.min(100, Math.round((t.ram_used_gb / t.ram_total_gb) * 100)); },
    ramHbPct(t) { return (!t || !t.ram_total_gb) ? 0 : Math.min(100, ((t.ram_hb_gb || 0) / t.ram_total_gb) * 100).toFixed(1); },
    workerCpuSourcePref() {
      const s = this.state?.settings?.worker_cpu_source || this.state?.settings?.telemetry_source;
      return (s === 'system' || s === 'hb' || s === 'both') ? s : 'both';
    },
    workerRamSourcePref() {
      const s = this.state?.settings?.worker_ram_source || this.state?.settings?.telemetry_source;
      return (s === 'system' || s === 'hb' || s === 'both') ? s : 'both';
    },
    ramFormatPref() {
      const f = this.state?.settings?.ram_format;
      return (f === 'gb_ratio' || f === 'gb_pct' || f === 'pct_gb' || f === 'pct_only') ? f : 'gb_ratio';
    },
    formatSysRam(t, decimals = 1) {
      const used = Number(t?.ram_used_gb || 0).toFixed(decimals);
      const tot = Number(t?.ram_total_gb || 0).toFixed(decimals);
      const pct = this.ramPct(t);
      const fmt = this.ramFormatPref();
      const ratio = `${used}/${tot} GB`;
      if (fmt === 'gb_pct') return `${ratio} (${pct}%)`;
      if (fmt === 'pct_gb') return `${pct}% (${ratio})`;
      if (fmt === 'pct_only') return `${pct}%`;
      return ratio;
    },
    formatWorkerBubbleCpu(w) {
      const t = w?.telemetry || {};
      const src = this.workerCpuSourcePref();
      const cpuSys = Math.round(t.cpu_total || 0);
      const cpuHb = Math.round(t.cpu_hb || 0);
      if (src === 'hb') return `HB CPU: ${cpuHb}%`;
      if (src === 'system') return `CPU: ${cpuSys}%`;
      return `CPU: ${cpuSys}% (HB ${cpuHb}%)`;
    },
    formatWorkerBubbleRam(w) {
      const t = w?.telemetry || {};
      const src = this.workerRamSourcePref();
      const hbRam = Number(t.ram_hb_gb || 0).toFixed(1);
      if (src === 'hb') return `HB RAM: ${hbRam} GB`;
      const sysRam = this.formatSysRam(t, 1);
      if (src === 'system') return `RAM: ${sysRam}`;
      return `RAM: ${sysRam} (HB ${hbRam} GB)`;
    },
    formatHeaderClusterCpu() {
      const cs = this.clusterStats;
      const src = this.workerCpuSourcePref();
      if (src === 'hb') return `HB CPU ${Math.round(cs.weightedHbCpu)}%`;
      if (src === 'system') return `CPU ${Math.round(cs.weightedCpu)}%`;
      return `CPU ${Math.round(cs.weightedCpu)}% (HB ${Math.round(cs.weightedHbCpu)}%)`;
    },
  },
  created() {
    // stav už dorazil (viz konec souboru): první vykreslení rovnou s frontou, nebo se záložkou, na které se stránka obnovuje (2.20.0-dev.18)
    const nav = this.parseNavHash() || this.navFromHistory();
    if (nav) this.activeTab = nav.tab;
    if (window.HB_STATE1) this.stateTake(window.HB_STATE1);
  },
  mounted() {
    const boot = document.getElementById('hb-boot');
    if (boot) boot.remove();
    this.applyTheme();
    // Zavření nebo obnovení stránky s neuloženými změnami Nastavení → dotaz prohlížeče (2.16.0-dev.15, P27)
    this._onBeforeUnload = (ev) => {
      if (this.settingsDirty || this.secNetDirty || this.edDirtyUnsent()) {
        ev.preventDefault();
        ev.returnValue = '';
        return '';
      }
      return undefined;
    };
    window.addEventListener('beforeunload', this._onBeforeUnload);
    this.initHbTooltips();
    document.documentElement.setAttribute('lang', this.uiLang);
    this.updateDynamicFavicon();
    this.checkHeaderWorkersOverflow();
    this.syncPulseAnimations();
    // co není hned vidět, až po prvním vykreslení: zbytek karet fronty, první stránka Dokončených, přihlášení, nová verze na GitHubu
    requestAnimationFrame(() => setTimeout(() => {
      this.queueShown = Math.max(this.queueShown, LIST_FIRST);
      this.prepShown = Math.max(this.prepShown, LIST_FIRST);
      this.securityRefreshSession();
    }, 50));
    setTimeout(() => { if (!this._histOn) this.fetchHistory(); }, 1000);
    setTimeout(() => this.checkGhcrUpdate(false, true), 2000);
    (window.HB_STATE1 ? Promise.resolve() : this.fetchState(true)).then(() => {
      window.HB_STATE1 = null;
      if (this.activeTab === 'settings' && this.state?.settingsSection === 'security') {
        this.securityOpen();
      }
      this.$nextTick(() => { this.initSortable(); this.checkHeaderWorkersOverflow(); this.syncPulseAnimations(); });
    });
    setTimeout(() => this.presetsLoad(), 2500);     // presety a výchozí preset (Nové úlohy, Nastavení) – 2.16.0-dev.3
    this.prepLoadPrefs();                            // Nové úlohy: filtr a řazení seznamu (2.16.0-dev.4)
    if (typeof ResizeObserver !== 'undefined' && this.$refs.headerTopRow) {
      this.resizeObserver = new ResizeObserver(() => { this.checkHeaderWorkersOverflow(); });
      this.resizeObserver.observe(this.$refs.headerTopRow);
      if (this.$refs.headerLogoBox) this.resizeObserver.observe(this.$refs.headerLogoBox);
    }
    window.addEventListener('resize', this.checkHeaderWorkersOverflow);
    window.addEventListener('keydown', this.onGlobalKeyDown);
    document.addEventListener('fullscreenchange', this.edFullChange);
    window.addEventListener('popstate', this.onPopState);
    window.addEventListener('hashchange', this.onHashChange);
    const initNav = this.parseNavHash() || this.navFromHistory();
    if (initNav && (initNav.tab !== 'queue')) this.navApply(initNav);
    this.pushNavHistory(true);                       // i vyčistí adresu (?v=… po aktualizaci, #záložka z odkazu)
    window.addEventListener('scroll', this.hideAllFloatingTips, true);
    this._onQueueScroll = () => { if (!this._queueRaf) this._queueRaf = requestAnimationFrame(() => { this._queueRaf = 0; this.listGrow(); }); };
    window.addEventListener('scroll', this._onQueueScroll, { passive: true });
    window.addEventListener('resize', this._onQueueScroll);
    window.addEventListener('dragenter', this.onWindowDragEnter, false);
    window.addEventListener('dragover', this.onWindowDragOver, false);
    window.addEventListener('dragleave', this.onWindowDragLeave, false);
    window.addEventListener('drop', this.onWindowDrop, false);
    this.pollTimer = setInterval(() => this.fetchState(false), 2000);
    this._onVisibility = () => { if (!document.hidden) this.onPageBack(); };
    document.addEventListener('visibilitychange', this._onVisibility);
    this.ghcrTimer = setInterval(() => this.checkGhcrUpdate(false, true), 5 * 60 * 1000);
    this.kofiTimer = setInterval(() => { this.kofiHour = new Date().getHours(); }, 60000);
    this.idlePanelTimer = setInterval(() => this.closeIdleWorkerPanels(), 10000);
    this.progTimer = setInterval(() => this._progTickRun(), 500);
  },
  beforeUnmount() {
    if (this._onBeforeUnload) window.removeEventListener('beforeunload', this._onBeforeUnload);
    if (this.pollTimer) clearInterval(this.pollTimer);
    if (this.progTimer) clearInterval(this.progTimer);
    if (this._onVisibility) document.removeEventListener('visibilitychange', this._onVisibility);
    if (this._backTimer) clearTimeout(this._backTimer);
    if (this.ghcrTimer) clearInterval(this.ghcrTimer);
    if (this.kofiTimer) clearInterval(this.kofiTimer);
    if (this.idlePanelTimer) clearInterval(this.idlePanelTimer);
    if (this._highlightWorkerTimer) clearTimeout(this._highlightWorkerTimer);
    if (this._delStatsTimer) clearTimeout(this._delStatsTimer);
    if (this._copiedTimer) clearTimeout(this._copiedTimer);
    if (this._bulkConfirmTimer) clearTimeout(this._bulkConfirmTimer);
    if (this._histDelSelTimer) clearTimeout(this._histDelSelTimer);
    if (this._forceReinstallTimer) clearTimeout(this._forceReinstallTimer);
    if (this._clearSmbTimer) clearTimeout(this._clearSmbTimer);
    Object.values(this._histDelTimers || {}).forEach(tid => clearTimeout(tid));
    if (this._prepTimer) clearTimeout(this._prepTimer);
    if (this._prepConfirmTimer) clearTimeout(this._prepConfirmTimer);
    if (this.resizeObserver) this.resizeObserver.disconnect();
    window.removeEventListener('resize', this.checkHeaderWorkersOverflow);
    window.removeEventListener('keydown', this.onGlobalKeyDown);
    document.removeEventListener('fullscreenchange', this.edFullChange);
    window.removeEventListener('popstate', this.onPopState);
    window.removeEventListener('hashchange', this.onHashChange);
    window.removeEventListener('scroll', this.hideAllFloatingTips, true);
    window.removeEventListener('dragenter', this.onWindowDragEnter, false);
    window.removeEventListener('dragover', this.onWindowDragOver, false);
    window.removeEventListener('dragleave', this.onWindowDragLeave, false);
    window.removeEventListener('drop', this.onWindowDrop, false);
  }
});

// Součásti webu (2.16.0-dev.18). R = kořenová aplikace (data, překlady, pomocné funkce).
// hb-job-tech: 3. řádek karty úlohy – preset, kodér, kvalita, počet zvukových stop a titulků výsledku (podrobnosti v popisku,
// tentýž plán jako v Přípravě a v editoru), Pre-Mux a odchylky od Nastavení. Stejně ve Frontě i v Dokončených (N7, N9).
HB_APP.component('hb-q', {
  // „?“ hned za názvem volby (2.17.0-dev.11): vysvětlení otevře a zavře; s Podrobnou nápovědou jsou vidět všechna a „?“ zmizí
  props: { k: { type: String, required: true }, a: { type: Array, default: () => [] } },
  computed: {
    R() { return this.$root; },
    open() { return Boolean(this.R.helpOpen[this.k]); }
  },
  template: `<button v-if="!R.helpDetailed" type="button" class="hb-help-q" :data-help-q="k" :class="open ? 'is-on' : ''" :aria-expanded="open" :aria-label="R.t('help_more')" :title="open ? null : R.t(k, ...a)" @click.stop.prevent="R.helpToggle(k)">?</button>`
});
HB_APP.component('hb-qp', {
  // „?“ tam, kde pod volbou není místo na text (karta workeru, lišta výběru, tabulky editoru – 2.20.0-dev.2): nápověda v bublině, myší po
  // najetí, na telefonu klepnutím. h = název volby, items = víc věcí najednou ([[název, text], …], třeba tlačítka lišty).
  props: { k: { type: String, default: '' }, a: { type: Array, default: () => [] }, h: { type: String, default: '' }, items: { type: Array, default: null } },
  computed: {
    text() { return this.k ? this.$root.t(this.k, ...this.a) : ''; },
    // text po řádcích „NÁZEV – co znamená“ (režimy výkonu) → názvy tučně jako u items
    lines() { const l = this.text.split('\n').map(x => x.split(' – ')); return l.length > 1 && l.every(x => x.length > 1) ? l.map(x => [x[0], x.slice(1).join(' – ')]) : null; },
    tip() { return { head: this.h, rows: [], items: (this.lines || []).concat(this.items || []), note: this.lines ? '' : this.text, help: true }; },
    aria() { return [this.text].concat((this.items || []).map(i => i[0] + ': ' + i[1])).filter(Boolean).join(' '); }
  },
  template: `<button type="button" class="hb-help-q" :data-help-q="k || h" data-hb-tip-rich :hbTip.prop="() => tip" :aria-label="$root.t('help_more') + (h ? ': ' + h : '')" :aria-description="aria" @click.stop.prevent>?</button>`
});
HB_APP.component('hb-help', {
  // Vysvětlení volby: nic, dokud ho neotevře „?“ (hb-q se stejným k, nebo k v o); always = vždy (rozbalovací část, průvodce)
  props: { k: { type: String, required: true }, a: { type: Array, default: () => [] }, o: { type: String, default: '' }, always: { type: Boolean, default: false } },
  computed: {
    R() { return this.$root; },
    all() { return this.always || this.R.helpDetailed; },
    show() { return this.all || this.R.helpOn(this.o || this.k); }
  },
  template: `<div v-if="show" class="hb-help" :class="all ? '' : 'hb-help-more'" :data-help="k">{{ R.t(k, ...a) }}</div>`
});

// Výběr barevného tématu (2.19.0-dev.2). Ukázka si barvy bere z tématu samotného (data-theme na kousku stránky), nemůže se rozejít.
HB_APP.component('hb-theme-pick', {
  computed: { R() { return this.$root; }, list() { return UI_THEMES; } },
  template: `<div class="grid grid-cols-2 sm:grid-cols-5 gap-2.5" role="radiogroup" :aria-label="R.t('set_theme')" data-theme-pick>
    <button v-for="x in list" :key="x" type="button" role="radio" :aria-checked="R.themeNow === x" @click="R.setTheme(x)" :class="R.themeNow === x ? 'is-on' : ''" class="hb-choice hb-thp" :data-theme-tile="x">
      <span :data-theme="x" class="block"><svg viewBox="0 0 120 68" class="block w-full rounded-md" aria-hidden="true"><rect width="120" height="68" class="p"/><rect x="6" y="6" width="46" height="5" rx="2.5" class="t"/><rect x="92" y="5" width="22" height="7" rx="2" class="a"/>
        <rect x="6.5" y="17.5" width="107" height="20" rx="3" class="c"/><rect x="11" y="22" width="16" height="4.5" rx="1.5" class="g"/><rect x="31" y="22" width="38" height="4" rx="2" class="t"/><rect x="31" y="30" width="60" height="3" rx="1.5" class="g"/>
        <rect x="6.5" y="42.5" width="107" height="20" rx="3" class="c"/><rect x="11" y="47" width="16" height="4.5" rx="1.5" class="w"/><rect x="31" y="47" width="30" height="4" rx="2" class="t"/><rect x="31" y="55" width="34" height="3" rx="1.5" class="w"/></svg></span>
      <span class="block mt-1.5 text-xs font-bold">{{ R.t('theme_' + x) }}</span><span class="block text-[11px] text-slate-400 leading-snug">{{ R.t('theme_' + x + '_d') }}</span>
    </button>
  </div>`
});

// Zařazení ve frontě (2.19.0-dev.3): ikona na kartě čekající úlohy a v liště výběru (bez job), nabídka s časy dokončení. S vypnutou
// chytrou frontou je jen u úloh, které už mají Jen na… / Kromě… – to platí vždycky, volby Kdy ne.
HB_APP.component('hb-place', {
  props: { job: { type: Object, default: null } },
  computed: {
    R() { return this.$root; },
    id() { return this.job ? this.job.id : -1; },
    open() { return this.R.place.id === this.id; },
    set() { return Boolean(this.job && (this.job.run_when || this.job.due || this.job.pin)); },
    due() {
      const R = this.R, at = this.job ? Number(this.job.due || 0) : 0, x = R.place.data && R.place.data.when.due;
      return { on: at > 0, sub: at ? R.t('sq_opt_due', R.dayText(at, 'to')) : R.t('sq_opt_due_any'), end: at && x ? R.whenText(x.e) : '', note: R.placeDueNote() };
    },
    opts() {
      const R = this.R, d = this.R.place.data, cur = this.job && !this.job.due ? Number(this.job.run_when || 0) : null;
      return [['plan', 0], ['now', 2], ['next', 1], ['last', -1]].map(([k, v]) => {
        const x = d && d.when[k];
        let sub = R.t({ plan: 'sq_opt_plan_any', now: 'sq_opt_now_any', next: 'sq_opt_next_any', last: 'sq_opt_last' }[k]);
        if (d && !x) sub = R.t(k === 'now' ? 'sq_opt_now_no' : 'sq_opt_none');
        else if (x && k === 'plan') sub = x.s <= R.srvNow() + 120 ? R.t('sq_opt_start_now', x.w) : R.t('sq_opt_start', R.whenText(x.s), x.w);
        else if (x && k === 'now') sub = R.t(x.stops ? 'sq_opt_now' : 'sq_opt_start_now', x.w);
        else if (x && k === 'next') sub = R.t('sq_opt_next', x.w);
        return { k, v, on: cur === v, sub, end: x ? R.whenText(x.e) : '', no: Boolean(d && !x) };
      });
    },
    workers() {
      const d = this.R.place.data;
      return d ? d.workers : (this.R.state.workers || []).map(w => ({ name: w.worker_name, online: w.is_online, why: '' }));
    }
  },
  template: `<div class="relative" data-place>
    <button type="button" @click.stop="R.placeToggle(id, $event)" :class="open || set ? 'is-on' : ''" class="group hb-btn-sq text-sky-400 hover:text-sky-300" :aria-label="job ? R.placeLabel(job) : R.t('sq_place')" :aria-expanded="open" data-place-btn>
      <span class="ico-box" v-html="R.ico(job ? R.placeIcon(job.run_when, job.due) : 'place', 'w-5 h-5')"></span><span class="hb-btn-expand">{{ job ? R.placeLabel(job) : R.t('sq_place') }}</span></button>
    <div v-if="open" class="fixed inset-0 z-30 max-sm:bg-black/50 max-sm:z-[79]" @click="R.placeClose()"></div>
    <div v-if="open" class="hb-place" :class="R.place.up ? 'is-up' : ''" role="dialog" :aria-label="R.t('sq_place')" data-place-menu>
      <template v-if="R.sqOn"><div class="hb-place-h">{{ R.t('sq_place_when') }}<span v-if="!job"> · {{ R.t('sq_place_n', R.placeIds().length) }}</span></div>
      <button v-for="o in opts" :key="o.k" type="button" @click="R.placeSet({ when: o.v }, true)" :disabled="o.no && o.k === 'now' || R.place.busy" :class="o.on ? 'is-on' : ''" class="hb-place-o" :aria-pressed="o.on" :data-place-when="o.k">
        <span class="ico-box shrink-0" :class="o.on ? 'text-sky-300' : 'text-slate-300'" v-html="R.ico(o.v ? R.placeIcon(o.v) : 'clock', 'w-5 h-5')"></span>
        <span class="min-w-0"><b>{{ R.t('sq_when_' + o.k) }}</b><small>{{ o.sub }}</small></span><span class="hb-place-e">{{ o.end || (job && !R.place.data && !R.place.err ? '…' : '') }}</span></button>
      <button type="button" @click="R.placeDueOpen()" :disabled="R.place.busy" :class="[due.on ? 'is-on' : '', R.place.due ? 'is-open' : '']" class="hb-place-o" :aria-pressed="due.on" :aria-expanded="Boolean(R.place.due)" data-place-when="due">
        <span class="ico-box shrink-0" :class="due.on ? 'text-sky-300' : 'text-slate-300'" v-html="R.ico('flag', 'w-5 h-5')"></span>
        <span class="min-w-0"><b>{{ R.t('sq_when_due') }}</b><small>{{ due.sub }}</small></span><span class="hb-place-e">{{ due.end }}</span></button>
      <div v-if="R.place.due" class="hb-place-due" data-place-due-form>
        <div class="flex flex-wrap items-center gap-2"><select name="place_due_day" :aria-label="R.t('sq_due_day')" :value="R.place.due.day" @change="R.placeDuePick('day', $event.target.value)" class="hb-field flex-1 min-w-0"><option v-for="x in R.dueDays()" :key="x.n" :value="x.n">{{ x.t }}</option></select>
          <select name="place_due_time" :aria-label="R.t('sq_due_time')" :value="R.place.due.time" @change="R.placeDuePick('time', $event.target.value)" class="hb-field font-mono"><option v-for="x in R.dueTimes()" :key="x" :value="x">{{ x }}</option></select>
          <button type="button" @click="R.placeSet({ due: R.dueTs(R.place.due) }, true)" :disabled="R.place.busy" class="hb-btn hb-btn-pri hb-btn-s" data-place-due-set>{{ R.t('sq_due_set') }}</button></div>
        <div class="text-xs mt-1.5" :class="due.note[1] ? 'text-amber-300' : 'text-slate-400'" data-place-due-note>{{ due.note[0] }}</div></div></template>
      <div class="hb-place-h" :class="R.sqOn ? 'hb-place-h2' : ''">{{ R.t('sq_place_where') }}</div>
      <div class="hb-place-w"><button v-for="x in [['', 'any'], ['only', 'only'], ['not', 'not']]" :key="x[1]" type="button" @click="R.placeKind(x[0])" :class="R.place.kind === x[0] ? 'is-on' : ''" class="hb-pill hb-pill-sky" :aria-pressed="R.place.kind === x[0]" :data-place-kind="x[1]">{{ R.t('sq_pin_' + x[1]) }}</button></div>
      <div v-if="R.place.kind" class="hb-place-l" data-place-workers><div class="text-xs text-slate-400">{{ R.t('sq_pin_' + R.place.kind + '_h') }}</div>
        <label v-for="w in workers" :key="w.name" :class="w.why ? 'opacity-50' : 'cursor-pointer'"><input type="checkbox" :name="'place_' + w.name" :checked="R.place.names.includes(w.name)" :disabled="Boolean(w.why) && !R.place.names.includes(w.name) || R.place.busy" @change="R.placeWorker(w.name)" class="w-4 h-4 rounded bg-slate-950 border-slate-600 text-sky-500">
          <span class="min-w-0"><span class="font-semibold text-slate-100">{{ w.name }}</span> <small v-if="w.why || !w.online" class="ml-1">{{ w.why ? R.t('sq_cant_' + w.why) : R.t('sq_pin_offline') }}</small></span></label></div>
      <div v-if="R.place.err" class="text-xs text-rose-300 px-2 pt-2" role="alert" data-place-err>{{ R.place.err }}</div>
    </div></div>`
});

// Tlačítko Probudit s textem (2.19.0-dev.4) – Plán a Monitoring; na kartě workeru je stejná akce jako ikona v řadě tlačítek
HB_APP.component('hb-wake', {
  props: { w: { type: Object, required: true } },
  computed: { R() { return this.$root; }, k() { return this.R.workerWake(this.w); } },
  template: `<button v-if="k" type="button" @click.stop="R.wakeWorker(w)" :disabled="k.busy" :title="k.tip" class="hb-btn hb-btn-pri hb-btn-s shrink-0" data-wake><span class="ico-box" :class="k.busy ? 'hb-sync-pulse' : ''" v-html="R.ico('sun', 'w-4 h-4')"></span><span>{{ R.t(k.busy ? 'wake_busy' : 'wake_btn') }}</span></button>`
});

// Hodiny režimu NIGHT (2.19.0-dev.4): od–do po půlhodinách („22:00-06:00“). Výběr, ne pole pro čas – to by podle jazyka prohlížeče
// psalo AM / PM.
HB_APP.component('hb-night', {
  props: { modelValue: { type: String, default: '22:00-06:00' }, name: { type: String, default: 'night' } },
  emits: ['update:modelValue'],
  computed: {
    R() { return this.$root; },
    parts() { return [this.R.nightPart(this.modelValue, 0), this.R.nightPart(this.modelValue, 1)]; }
  },
  methods: {
    times(cur) {
      const out = Array.from({ length: 48 }, (_, n) => String(n >> 1).padStart(2, '0') + (n % 2 ? ':30' : ':00'));
      return out.includes(cur) ? out : [...out, cur].sort();
    },
    set(i, ev) {
      const p = [...this.parts];
      p[i] = ev.target.value;
      if (p[0] !== p[1]) { this.$emit('update:modelValue', p.join('-')); return; }
      ev.target.value = this.parts[i];
      this.R.toast(this.R.t('wrk_night_same'), 'warn');
    }
  },
  template: `<span class="inline-flex flex-wrap items-center gap-2" data-night><template v-for="i in [0, 1]" :key="i"><span class="font-semibold text-slate-200">{{ R.t(i ? 'wrk_night_to' : 'wrk_night_from') }}</span>
    <select :name="name + (i ? '_to' : '_from')" :aria-label="R.t(i ? 'wrk_night_to' : 'wrk_night_from')" :value="parts[i]" @change="set(i, $event)" class="hb-field font-mono"><option v-for="x in times(parts[i])" :key="x" :value="x">{{ x }}</option></select></template></span>`
});

// Ukázka se zvukem (2.20.0-dev.12): přehrávač nad editorem nebo detailem zdroje; místo, stopa a titulky jdou změnit přímo v něm
HB_APP.component('hb-sample', {
  computed: { R() { return this.$root; }, S() { return this.R.sample; } },
  mounted() { this.$el.focus(); },
  template: `<div class="hb-modal-ov !z-[90] outline-none" role="dialog" aria-modal="true" :aria-label="R.t('smp_title')" tabindex="-1" @click.self="R.sampleClose()" data-sample>
    <div class="hb-card hb-modal hb-modal-l sm:p-5 space-y-3 text-xs">
      <div class="flex items-start justify-between gap-3">
        <div class="min-w-0"><h3 class="text-base font-bold text-white">{{ R.t('smp_title') }}<hb-qp k="smp_help" :h="R.t('smp_title')"></hb-qp></h3><div class="font-mono text-slate-400 truncate" :title="S.name">{{ S.name }}</div></div>
        <button type="button" @click="R.sampleClose()" :aria-label="R.t('aria_close_modal')" class="hb-btn hb-btn-ghost hb-btn-mute hb-btn-s hb-btn-ico shrink-0" data-sample-close><span class="ico-box" v-html="R.ico('x', 'w-4 h-4')"></span></button>
      </div>
      <div class="bg-black rounded-lg overflow-hidden aspect-video flex items-center justify-center text-sm" data-sample-box>
        <video v-if="S.url" :key="S.url" :src="S.url" controls autoplay playsinline class="w-full h-full" @error="S.url = ''; S.err = R.t('smp_no_play')" data-sample-video></video>
        <div v-else-if="S.err" class="p-6 text-center space-y-2"><div class="text-amber-300" data-sample-err>{{ S.err }}</div><button type="button" @click="R.sampleLoad(true)" class="hb-link">{{ R.t('frames_retry') }}</button></div>
        <div v-else class="p-6 text-sky-300 flex items-center gap-2" role="status" data-sample-busy><span class="ico-box animate-spin shrink-0" v-html="R.ico('refresh', 'w-4 h-4')"></span>{{ R.sampleText() }}</div>
      </div>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div class="hb-seg hb-seg-l" role="group" :aria-label="R.t('smp_place')"><button type="button" @click="R.sampleSet({ i: S.i - 1 })" :aria-label="R.t('ed_frames_prev')" data-sample-go="-1">‹</button><span class="px-2 self-center font-mono text-slate-200" data-sample-pos>{{ S.i + 1 }}/{{ S.n }}<template v-if="S.pos !== null"> · {{ R.edFrameTime(S) }}</template></span><button type="button" @click="R.sampleSet({ i: S.i + 1 })" :aria-label="R.t('ed_frames_next')" data-sample-go="1">›</button></div>
        <label v-if="S.at.length" class="flex items-center gap-2 min-w-0 flex-1 basis-60"><span class="text-slate-300 shrink-0">{{ R.t('ed_tab_audio') }}</span><select name="smp_audio" :value="S.audio" @change="R.sampleSet({ audio: Number($event.target.value) })" class="hb-field min-w-0 flex-1" data-sample-audio><option v-for="x in S.at" :key="x.tn" :value="x.tn">{{ x.label }}</option></select></label>
        <label v-if="S.st.length" class="flex items-center gap-2 min-w-0 flex-1 basis-60"><span class="text-slate-300 shrink-0">{{ R.t('ed_tab_subtitles') }}</span><select name="smp_sub" :value="S.sub" @change="R.sampleSet({ sub: Number($event.target.value) })" class="hb-field min-w-0 flex-1" data-sample-sub><option :value="0">{{ R.t('smp_no_sub') }}</option><option v-for="x in S.st" :key="x.tn" :value="x.tn">{{ x.label }}</option></select></label>
      </div>
      <div v-if="S.sub" class="text-slate-400" data-sample-note>{{ R.t('smp_sub_note') }}</div>
    </div>
  </div>`
});

// Velikost souboru podle ukázek (2.20.0-dev.16): co zabere současné nastavení, tabulka vyzkoušených nastavení a přidání dalších
HB_APP.component('hb-size', {
  computed: {
    R() { return this.$root; }, S() { return this.R.sizeW; }, d() { return this.S.d; }, T() { return this.R.ed.task || {}; }, Q() { return this.R.edQuality; },
    cur() { return this.d.rows.find(r => r.cur) || null; },
    now() { return this.cur && this.cur.b ? this.cur : this.d.cur || {}; },                      // změřené, jinak odhad
    run() { return (this.cur && this.cur.run) || null; },
    parts() {
      const n = this.now, v = n.v || Math.max(0, (n.b || 0) - (n.a || 0) - (n.s || 0));
      return v ? [{ k: 'v', cls: 'bg-sky-400', name: this.R.t('sz_pic'), b: v }, { k: 'a', cls: 'bg-indigo-400', name: this.R.t('ed_tab_audio'), b: n.a || 0 }, { k: 's', cls: 'bg-slate-400', name: this.R.t('ed_tab_subtitles'), b: n.s || 0 }] : [];
    },
    status() {
      const R = this.R, r = this.run, n = this.now;
      if (!this.d.cq) return R.t('sz_fixed');
      if (r && !r.err) return R.t('sz_measuring', this.cur.n, r.n) + (r.w.length ? ' · ' + r.w.join(', ') : '') + this.left(this.cur);
      if (n.n) return R.t('sz_measured', n.n) + (n.q ? ' ' + R.t('sz_guess', n.q) : '');
      return R.t(n.nr ? 'sz_near' : n.b ? 'sz_hist' : 'sz_none');
    },
    top() { return Math.max(1, ...this.d.rows.map(r => r.b || 0)); },
    flat() { return this.d.rows.some(r => r.pic && r.pic.f >= 10); },                             // pruhování hrozí: kolik obrazu je vyhlazeného, ukázat u všech řádků
    step() { return Number(this.Q.max) > 52 ? 4 : 2; },
    both() { const q = Number(this.T.Quality); return [q - this.step, q + this.step].filter(x => x >= Number(this.Q.min) && x <= Number(this.Q.max)); }
  },
  methods: {
    num(x) { return Number(x).toLocaleString(this.R.uiLang === 'cs' ? 'cs-CZ' : 'en-US'); },
    left(r) {                                                        // podle toho, jak rychle ukázky přibývají
      const x = r.run, done = r.n - x.n0;
      return done >= 3 && x.n > r.n ? ' · ' + this.R.t('sz_left', this.R.durText(x.s / done * (x.n - r.n))) : '';
    },
    qName(id) { const e = ((this.R.edOpts || {}).video || []).find(v => v.id === id); return ((e || {}).quality || {}).name || 'RF'; },
    title(r) { const l = r.l; return [l.rf != null ? this.qName(l.enc) + ' ' + this.num(l.rf) : this.num(l.br) + ' kb/s', l.pre].filter(Boolean).join(' · '); },
    // v čem dalším se řádek liší od nastavení v editoru
    sub(r) {
      const R = this.R, a = this.T, b = r.t, out = [], enc = x => ((R.edOpts || {}).video || []).find(v => v.id === x), J = x => JSON.stringify(x ?? null);
      if (r.l.pk && r.l.pk !== R.ed.presetKey) out.push(r.l.pn);
      if (r.l.enc !== (a.VideoEncoder || {}).ShortName) out.push((enc(r.l.enc) || {}).name || r.l.enc);
      if (Number(a.Width) !== Number(b.Width) || Number(a.Height) !== Number(b.Height)) out.push(b.Width + ' × ' + b.Height);
      else if (J(a.Cropping) !== J(b.Cropping)) out.push(R.t('sz_diff_crop'));
      const keys = Object.keys(b).filter(k => J(a[k]) !== J(b[k])), flt = /^(Deinterlace|CombDetect|Detelecine|Denoise|Sharpen|Deblock|Deband|Bm3d|BM3D|Colourspace|ChromaSmooth|Grayscale|Custom)/;
      if (!r.cur && keys.some(k => flt.test(k))) out.push(R.t('sz_diff_flt'));
      if (!r.cur && keys.some(k => /^(ExtraAdvancedArguments|VideoTunes|VideoProfile|VideoLevel|MultiPass|Framerate|FramerateMode)$/.test(k) && !(k === 'ExtraAdvancedArguments' && !a[k] && !b[k]))) out.push(R.t('sz_diff_adv'));
      return out.join(' · ');
    },
    seg(r) { return ['v', 'a', 's'].map(k => ({ k, cls: { v: 'bg-sky-400', a: 'bg-indigo-400', s: 'bg-slate-400' }[k], w: (r[k] || 0) / this.top * 100 })); },
    // kolik slabé kresby a zrna zdroje v převodu zůstane (2.20.0-dev.22)
    picTip(p) { const R = this.R; return [p.k != null && R.t('sz_faint', p.k), p.g != null && R.t('sz_grain', p.g), R.t('sz_from', p.n)].filter(Boolean).join(', '); },
    picDark(p) { return p.d != null ? this.R.t('sz_dark', p.d) : ''; },
    picFlat(p) { return p.f != null && this.flat ? this.R.t('sz_flat_n', p.f) : ''; },
    like(r) { return r.pic && r.pic.rf != null && !r.cur ? this.R.t('sz_like', this.qName((this.cur || r).l.enc), this.num(r.pic.rf)) : ''; },
    diff(r) { const b = this.now.b; if (!b || !r.b || r.cur) return ''; const p = Math.round((r.b / b - 1) * 100); return (p > 0 ? '+' : p < 0 ? '−' : '') + Math.abs(p) + ' %'; },
    add(list) { this.R.sizeAct('add', { add: list }); },
    addOne() {
      const a = this.S.add, x = {};
      if (a.pk) x.preset = a.pk;
      if (String(a.rf) !== '') x.rf = Number(a.rf);
      if (a.pre) x.pre = a.pre;
      if (Object.keys(x).length) this.add([x]);
    }
  },
  mounted() { this.$el.focus(); },
  template: `<div class="hb-modal-ov !z-[90] outline-none" role="dialog" aria-modal="true" :aria-label="R.t('sz_title')" tabindex="-1" @click.self="R.sizeClose()" data-size>
    <div class="hb-card hb-modal hb-modal-l sm:p-5 space-y-3 text-xs">
      <div class="flex items-start justify-between gap-3">
        <div class="min-w-0"><h3 class="text-base font-bold text-white">{{ R.t('sz_title') }}<hb-qp k="sz_help" :h="R.t('sz_title')"></hb-qp></h3><div class="font-mono text-slate-400 truncate" :title="R.ed.outName">{{ R.ed.outName }}</div></div>
        <button type="button" @click="R.sizeClose()" :aria-label="R.t('aria_close_modal')" class="hb-btn hb-btn-ghost hb-btn-mute hb-btn-s hb-btn-ico shrink-0" data-size-close><span class="ico-box" v-html="R.ico('x', 'w-4 h-4')"></span></button>
      </div>
      <div v-if="S.err" class="text-amber-300" role="status" data-size-err>{{ S.err }}</div>
      <div v-if="!d && !S.err" class="p-6 text-sky-300 flex items-center gap-2" role="status"><span class="ico-box animate-spin shrink-0" v-html="R.ico('refresh', 'w-4 h-4')"></span>{{ R.t('ed_try_wait') }}</div>
      <template v-if="d">
        <div class="hb-well p-3 sm:p-4 space-y-2.5" data-size-now>
          <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <span class="text-2xl font-bold text-white tabular-nums" data-size-total>{{ now.b ? '≈ ' + R.estGb(now.b) : '—' }}</span>
            <span v-if="now.b" class="text-sm text-slate-300" data-size-range>{{ R.t('sz_range', ...R.estGb2(now.lo, now.hi)) }}</span>
            <span v-if="now.b && d.src" class="sm:ml-auto" :class="now.b > 0.75 * d.src ? 'text-amber-300 font-bold' : 'text-slate-400'" data-size-src>{{ R.t('sz_of_src', Math.round(now.b / d.src * 100), R.estGb(d.src)) }}</span>
          </div>
          <div v-if="parts.length" class="flex h-2.5 rounded overflow-hidden bg-slate-800"><i v-for="p in parts" :key="p.k" class="block h-full" :class="p.cls" :style="{ width: p.b / now.b * 100 + '%' }"></i></div>
          <div v-if="parts.length" class="flex flex-wrap gap-x-5 gap-y-1 text-slate-300"><span v-for="p in parts.filter(x => x.b)" :key="p.k" :data-size-part="p.k"><i class="inline-block w-2.5 h-2.5 rounded-sm mr-1.5 align-[-1px]" :class="p.cls"></i>{{ p.name }} <b class="text-slate-200">{{ R.estGb(p.b) }}</b></span></div>
          <div v-if="cur && cur.pic && cur.pic.k != null" class="text-slate-300" data-size-pic>{{ R.t('sz_keeps', cur.pic.k) }}<template v-if="cur.pic.d != null">{{ R.t('sz_keeps_dark', cur.pic.d) }}</template>.<template v-if="cur.pic.f >= 10">{{ ' ' + R.t('sz_flat', cur.pic.f) }}</template></div>
          <div class="flex flex-wrap items-center gap-x-3 gap-y-2">
            <span v-if="run && !run.err" class="ico-box text-sky-300 animate-spin" v-html="R.ico('refresh', 'w-4 h-4')"></span>
            <span class="min-w-0" :class="run && run.err ? 'text-amber-300' : 'text-slate-300'" role="status" data-size-status>{{ run && run.err ? R.framesErrText(run.err) : d.cq && !d.can && !now.n ? R.framesErrText(d.why) : status }}</span>
            <template v-if="d.cq && d.can">
              <button v-if="d.busy" type="button" @click="R.sizeAct('stop')" :disabled="S.busy" class="hb-btn hb-btn-sec hb-btn-xs" data-size-stop>{{ R.t('sz_stop') }}</button>
              <button v-else-if="!cur || !cur.n || run" type="button" @click="R.sizeAct('run')" :disabled="S.busy" class="hb-btn hb-btn-sec hb-btn-xs" data-size-run>{{ R.t(run ? 'frames_retry' : 'sz_measure') }}</button>
              <button v-else-if="cur.n < 43" type="button" @click="R.sizeAct('more', { sig: cur.sig })" :disabled="S.busy" :title="R.t('sz_more_tip')" class="hb-btn hb-btn-sec hb-btn-xs" data-size-more>{{ R.t('sz_more') }}</button>
            </template>
          </div>
        </div>
        <div v-if="d.rows.length > 1 || (d.rows.length && !cur)" class="overflow-x-auto" data-size-rows><table class="hb-tbl">
          <thead><tr><th>{{ R.t('sz_col_set') }}</th><th class="hidden sm:table-cell w-1/5"></th><th>{{ R.t('sz_col_size') }}</th><th class="hidden sm:table-cell">{{ R.t('sz_pic') }}</th><th class="hidden sm:table-cell">{{ R.t('sz_col_time') }}</th><th></th></tr></thead>
          <tbody><tr v-for="r in d.rows" :key="r.sig" :class="r.cur ? 'bg-slate-800/50' : ''" :data-size-row="r.sig">
            <td><div class="font-bold text-slate-200 sm:whitespace-nowrap">{{ title(r) }}<span v-if="r.cur" class="hb-chip hb-chip-sky ml-2 whitespace-nowrap">{{ R.t('sz_cur') }}</span></div><div v-if="sub(r)" class="text-slate-400 mt-0.5">{{ sub(r) }}</div>
              <div v-if="r.pic && r.pic.k != null" class="sm:hidden text-slate-400 mt-0.5">{{ R.t('sz_pic') }} {{ r.pic.k }}&nbsp;%<template v-if="picDark(r.pic)">, {{ picDark(r.pic) }}</template><template v-if="picFlat(r.pic)">, {{ picFlat(r.pic) }}</template><template v-if="like(r)"> · {{ like(r) }}</template></div>
              <div v-if="r.run" class="mt-0.5 flex items-center gap-1.5" :class="r.run.err ? 'text-amber-300' : 'text-sky-300'"><span v-if="!r.run.err" class="ico-box animate-spin" v-html="R.ico('refresh', 'w-3 h-3')"></span>{{ r.run.err ? R.framesErrText(r.run.err) : R.t('sz_n_of', r.n, r.run.n) }}</div></td>
            <td class="hidden sm:table-cell align-middle"><div class="flex h-2 rounded overflow-hidden bg-slate-800 mt-1.5"><i v-for="x in seg(r)" :key="x.k" class="block h-full" :class="x.cls" :style="{ width: x.w + '%' }"></i></div></td>
            <td class="whitespace-nowrap tabular-nums"><template v-if="r.b"><b class="text-slate-200">{{ R.estGb(r.b) }}</b><span v-if="diff(r)" class="ml-2 text-slate-400">{{ diff(r) }}</span><div class="text-slate-400 mt-0.5">{{ R.estGb2(r.lo, r.hi).join(' – ') }}</div></template><span v-else class="text-slate-500">—</span></td>
            <td class="hidden sm:table-cell whitespace-nowrap tabular-nums" data-size-picc><template v-if="r.pic && r.pic.k != null"><span class="cursor-help" :title="picTip(r.pic)"><b class="text-slate-200">{{ r.pic.k }} %</b><span v-if="picDark(r.pic)" class="ml-2 text-slate-400">{{ picDark(r.pic) }}</span></span><div v-if="picFlat(r.pic)" class="text-slate-400 mt-0.5" data-size-flat>{{ picFlat(r.pic) }}</div><div v-if="like(r)" class="text-slate-400 mt-0.5">{{ like(r) }}</div></template><span v-else class="text-slate-500">—</span></td>
            <td class="hidden sm:table-cell whitespace-nowrap"><span v-if="r.eta.s" :title="R.t('sz_time_tip', r.eta.w)" class="cursor-help">{{ R.durText(r.eta.s) }}</span><span v-else class="text-slate-500">—</span></td>
            <td class="whitespace-nowrap"><div class="flex flex-col sm:flex-row items-end sm:items-center justify-end gap-1"><button v-if="!r.cur" type="button" @click="R.sizeUse(r)" :disabled="S.busy || R.ed.busy" class="hb-btn hb-btn-sec hb-btn-xs" data-size-use>{{ R.t('sz_use') }}</button>
              <span v-if="!r.cur && !r.run && r.n < 43 && d.can" class="hidden sm:inline"><button type="button" @click="R.sizeAct('more', { sig: r.sig })" :disabled="S.busy" :title="R.t('sz_more_tip')" class="hb-btn hb-btn-ghost hb-btn-xs" data-size-more>{{ R.t('sz_more') }}</button></span>
              <button type="button" @click="R.sizeAct('drop', { sig: r.sig })" :disabled="S.busy" :aria-label="R.t('sz_del')" :title="R.t('sz_del')" class="hb-btn hb-btn-ghost hb-btn-mute hb-btn-xs hb-btn-ico" data-size-del><span class="ico-box" v-html="R.ico('x', 'w-3.5 h-3.5')"></span></button></div></td>
          </tr></tbody></table></div>
        <div v-if="d.can" class="space-y-2" data-size-add>
          <div class="font-bold text-slate-200">{{ R.t('sz_cmp') }}</div>
          <div class="flex flex-wrap items-center gap-2">
            <button v-if="d.cq && both.length" type="button" @click="add(both.map(q => ({ rf: q })))" :disabled="S.busy" class="hb-btn hb-btn-sec hb-btn-s" data-size-both>{{ Q.name }} {{ both.map(num).join(R.t('sz_and')) }}</button>
            <select name="size_preset" :aria-label="R.t('ed_lbl_preset')" v-model="S.add.pk" @change="S.add.pre = ''" class="hb-field min-w-0 flex-1 basis-52"><option value="">{{ R.t('sz_same_preset') }}</option><optgroup v-for="g in R.edPresetGroups" :key="g.label" :label="g.label"><option v-for="p in g.items" :key="p.key" :value="p.key">{{ R.edPresetLabel(p) }}</option></optgroup></select>
            <label class="flex items-center gap-1.5"><span class="text-slate-300">{{ Q.name }}</span><input type="number" name="size_rf" v-model="S.add.rf" :min="Q.min" :max="Q.max" :step="Q.step || 1" :placeholder="S.add.pk ? '' : num(T.Quality)" class="hb-field font-mono w-20" @keydown.enter="addOne()"></label>
            <select v-if="!S.add.pk && R.edEncLists.presets.length" name="size_pre" :aria-label="R.t('ed_vid_preset')" v-model="S.add.pre" class="hb-field font-mono"><option value="">{{ (T.VideoPreset || {}).ShortName || '—' }}</option><option v-for="x in R.edEncLists.presets.filter(y => y !== (T.VideoPreset || {}).ShortName)" :key="x" :value="x">{{ x }}</option></select>
            <button type="button" @click="addOne()" :disabled="S.busy || !(S.add.pk || String(S.add.rf) !== '' || S.add.pre)" class="hb-btn hb-btn-pri hb-btn-s" data-size-addone>{{ R.t('sz_measure') }}</button>
          </div>
        </div>
      </template>
    </div>
  </div>`
});

// Náhled editoru přes celou obrazovku (2.19.0-dev.4): stejné ovládání jako v záložce Rozměry (kliknutí = Po převodu / Původní, tažení
// při 100 %), k tomu šipky, mezerník a Esc. Lišty po 3 s bez pohybu zmizí, ať je vidět celý obraz.
HB_APP.component('hb-ed-full', {
  data() { return { ar: 16 / 9, quiet: false }; },
  computed: {
    R() { return this.$root; }, fr() { return this.R.ed.fr; },
    bands() {
      const c = this.R.edCropBox;
      return c && c.any ? [{ top: 0, left: 0, right: 0, height: c.t + '%' }, { bottom: 0, left: 0, right: 0, height: c.b + '%' },
        { top: c.t + '%', bottom: c.b + '%', left: 0, width: c.l + '%' }, { top: c.t + '%', bottom: c.b + '%', right: 0, width: c.r + '%' }] : [];
    },
    line() { const c = this.R.edCropBox; return c ? { top: c.t + '%', bottom: c.b + '%', left: c.l + '%', right: c.r + '%' } : {}; },
    view() { const big = this.R.edFrame100(); return this.fr.zoom === '100' ? (big && big.view === 'source' ? 'source' : 'result') : (this.R.edBigReady ? this.R.edFrameShown() : 'source'); }
  },
  methods: {
    wake() { this.quiet = false; clearTimeout(this._t); this._t = setTimeout(() => { this.quiet = true; }, 3000); },
    size(ev) { if (ev.target.naturalHeight) this.ar = ev.target.naturalWidth / ev.target.naturalHeight; }
  },
  mounted() { this.wake(); },
  beforeUnmount() { clearTimeout(this._t); },
  template: `<div class="hb-full bg-black" :class="quiet ? 'is-quiet' : ''" role="dialog" aria-modal="true" :aria-label="R.t('ed_full')" tabindex="-1" @pointermove="wake" @pointerdown="wake" @keydown="wake" data-ed-full>
    <div class="hb-full-view" :class="fr.zoom === '100' ? '' : 'overflow-hidden'" data-ed-fr-view>
      <div v-if="fr.zoom === 'fit'" class="hb-full-fit" :style="{ '--ar': ar }" @pointerdown="R.edFrameDown($event)" @pointerup="R.edFrameUp()" @pointerleave="R.edFrameLeave()" @pointercancel="R.edFrameLeave()" @contextmenu.prevent data-ed-fr-fit>
        <img v-if="R.edFrameCur && R.edFrameCur.url" :src="R.edFrameCur.url" :alt="R.t('ed_frames_alt', fr.i + 1)" draggable="false" @load="size" :class="view === 'result' ? 'invisible' : ''">
        <img v-if="R.edBigReady" :src="fr.big.url" alt="" draggable="false" v-show="view === 'result'" class="hb-full-big">
        <template v-if="view === 'source'"><i v-for="(b, k) in bands" :key="k" class="hb-crop-band" :style="b"></i><i v-if="bands.length" class="hb-crop-line" :style="line"></i></template>
      </div>
      <div v-else-if="!fr.big || fr.big.state === 'pending'" class="m-auto p-6 text-sky-300 text-center">{{ R.t('frames_preparing_big') }}</div>
      <div v-else-if="fr.big.state !== 'ready'" class="m-auto p-6 text-center space-y-2"><div class="text-amber-300">{{ R.framesErrText(fr.big.err) }}</div><button type="button" @click="R.edFrameBigLoad()" class="hb-link">{{ R.t('frames_retry') }}</button></div>
      <div v-else class="relative inline-block m-auto shrink-0 select-none" :class="fr.drag ? 'cursor-grabbing' : 'cursor-grab'" @pointerdown="R.edPanDown($event)" @pointermove="R.edPanMove($event)" @pointerup="R.edPanUp()" @pointercancel="R.edPanUp(true)" @dragstart.prevent @contextmenu.prevent data-ed-fr-pan>
        <img :src="R.edFrame100().url" :alt="R.t('ed_frames_alt', fr.i + 1)" draggable="false" :style="R.edFrameImgStyle(R.edFrame100())" class="block" @load="R.edPanApply()">
        <template v-if="view === 'source'"><i v-for="(b, k) in bands" :key="k" class="hb-crop-band" :style="b"></i><i v-if="bands.length" class="hb-crop-line" :style="line"></i></template>
      </div>
    </div>
    <div class="hb-full-top"><span class="font-mono text-slate-200" data-ed-full-pos>{{ fr.i + 1 }}/{{ fr.frames.length }}<template v-if="R.edFrameCur"> · {{ R.edFrameTime(R.edFrameCur) }}</template></span>
      <span v-if="fr.bigBusy || fr.tryBusy" class="ico-box text-sky-300 animate-spin" v-html="R.ico('refresh', 'w-4 h-4')"></span>
      <span v-if="fr.real" class="text-xs min-w-0" :class="fr.tryErr ? 'text-amber-300' : 'text-slate-200'" data-ed-full-try>{{ fr.tryBusy ? R.edTryBusyText() : R.edTryText }}</span>
      <div class="flex flex-wrap items-center gap-2 ml-auto">
        <div class="hb-seg hb-seg-l"><button type="button" @click="R.edTryToggle()" :aria-pressed="fr.real" :class="fr.real ? 'is-on' : ''" data-ed-full-real>{{ R.t('ed_try') }}</button></div>
        <div class="hb-seg hb-seg-l" role="group" :aria-label="R.t('ed_frames_view')"><button v-for="m in ['result', 'source']" :key="m" type="button" @click="R.edFrameSet(m)" :aria-pressed="fr.mode === m" :class="view === m ? 'is-on' : ''" :data-ed-full-mode="m">{{ R.t('ed_frames_' + m) }}</button></div>
        <div class="hb-seg hb-seg-l" role="group" :aria-label="R.t('ed_frames_zoom')"><button v-for="z in ['fit', '100']" :key="z" type="button" @click="R.edFrameSet('', z)" :aria-pressed="fr.zoom === z" :class="fr.zoom === z ? 'is-on' : ''" :data-ed-full-zoom="z">{{ z === 'fit' ? R.t('ed_full_fit') : '100 %' }}</button></div>
        <button type="button" @click="R.edSample()" :aria-label="R.t('smp_title')" :title="R.t('smp_title')" class="hb-btn-sq" data-ed-full-sample><span class="ico-box" v-html="R.ico('play')"></span></button>
        <button type="button" @click="R.edFullClose()" :aria-label="R.t('ed_full_close')" :title="R.t('ed_full_close')" class="hb-btn-sq" data-ed-full-close><span class="ico-box" v-html="R.ico('x')"></span></button></div></div>
    <button v-for="d in fr.frames.length > 1 ? [-1, 1] : []" :key="d" type="button" @click="R.edFrameGo(fr.i + d)" :aria-label="R.t(d < 0 ? 'ed_frames_prev' : 'ed_frames_next')" :class="d < 0 ? 'left-3' : 'right-3'" class="hb-full-go" :data-ed-full-go="d">{{ d < 0 ? '‹' : '›' }}</button>
    <div v-if="fr.frames.length > 1" class="hb-full-strip"><button v-for="(f, k) in fr.frames" :key="k" type="button" @click="R.edFrameGo(k)" :aria-label="R.t('ed_frames_alt', k + 1)" :class="k === fr.i ? 'border-sky-400 ring-1 ring-sky-400' : 'border-slate-700 opacity-80 hover:opacity-100'" class="shrink-0 border rounded overflow-hidden bg-black cursor-pointer"><img v-if="f.url" :src="f.url" alt="" class="block h-12 w-auto"></button></div>
  </div>`
});

// Fronta → Plán (2.19.0-dev.3): časová osa po strojích – co běží, co přijde potom a kdy bude stroj volný
HB_APP.component('hb-queue-plan', {
  computed: { R() { return this.$root; }, P() { return this.R.queuePlan; } },
  methods: {
    tip(b) {
      const R = this.R, due = b.due ? '\n' + R.t(b.e > b.due ? 'sq_why_late' : 'sq_why_due', '', '', R.dayText(b.due, 'to')) : '';
      return b.t + '\n' + (b.run ? R.t('sq_tl_until', R.dayText(b.e, 'to')) : R.spanText(b.s, b.e)) + due;
    }
  },
  template: `<div class="hb-card p-4 space-y-3" data-queue-plan>
    <div v-if="!R.sqOn" class="text-sm text-slate-300" data-plan-whatif>{{ R.t('sq_tl_whatif') }}</div>
    <div v-for="a in R.sqAdvice" :key="a.w.worker_name" class="hb-well px-3.5 py-2.5 flex flex-wrap items-center gap-x-3 gap-y-2" :data-plan-advice="a.w.worker_name">
      <span class="ico-box shrink-0 text-indigo-300" v-html="R.ico(a.icon, 'w-5 h-5')"></span><span class="min-w-0 flex-1 basis-60 text-sm text-slate-200">{{ a.text }}</span>
      <button v-if="a.intake" type="button" @click="a.w.is_enabled = true; R.saveWorkerPolicy(a.w)" class="hb-btn hb-btn-pri hb-btn-s" data-plan-advice-intake><span class="ico-box" v-html="R.ico('intake-on', 'w-4 h-4')"></span><span>{{ R.t('sq_adv_intake_btn') }}</span></button>
      <hb-wake v-else-if="a.wake" :w="a.w"></hb-wake>
    </div>
    <div v-if="!P.rows.length" class="text-sm text-slate-400 py-6 text-center">{{ R.t('sq_tl_empty') }}</div>
    <div v-else class="hb-tl-wrap" tabindex="0"><div class="hb-tl" :style="{ '--tl-w': P.width + 'px' }">
      <div class="hb-tl-x"><span v-for="k in P.ticks" :key="k.k" :class="(k.day ? 'is-day' : '') + (k.l < 24 ? ' is-first' : '')" :style="{ left: k.l + 'px' }">{{ k.t }}</span></div>
      <div v-for="r in P.rows" :key="r.w + r.d" class="hb-tl-row" :data-plan-row="r.w">
        <div class="hb-tl-n"><span class="ico-box text-slate-400" v-html="R.ico(r.d === 'cpu' ? 'cpu' : 'gpu', 'w-4 h-4')"></span><span class="truncate">{{ r.w }}</span></div>
        <div class="hb-tl-b" :style="{ height: (r.n * 46 + 6) + 'px' }"><i v-for="k in P.ticks" :key="k.k" :class="k.day ? 'is-day' : ''" class="hb-tl-g" :style="{ left: k.l + 'px' }"></i>
          <button v-for="b in r.list" :key="b.id" type="button" @click="R.inspectJob(b.id)" :title="tip(b)" :class="b.cls" class="hb-tl-j" :style="{ left: b.l + 'px', width: b.wd + 'px', top: (b.k * 46 + 4) + 'px' }" :data-plan-job="b.id"><b><span v-if="b.due" class="ico-box inline-flex align-[-2px] mr-1" v-html="R.ico('flag', 'w-3 h-3')"></span>{{ b.t }}</b><small>{{ b.run ? R.t('sq_tl_until', R.dayText(b.e, 'to')) : R.spanText(b.s, b.e) }}<template v-if="b.four"> · 4K</template></small></button></div>
      </div></div></div>
    <div v-if="P.rows.length" class="flex flex-wrap gap-x-5 gap-y-1 text-xs text-slate-400"><span><i class="hb-tl-k is-run"></i>{{ R.t('sq_tl_run') }}</span><span><i class="hb-tl-k"></i>{{ R.t('sq_tl_plan') }}</span><span v-if="R.sqOn">{{ R.t('sq_tl_note') }}</span></div>
    <div v-if="P.nobody.length" class="text-xs text-amber-300" data-plan-nobody>{{ R.t('sq_tl_nobody', P.nobody.slice(0, 5).join(', ') + (P.nobody.length > 5 ? ' …' : '')) }}</div>
  </div>`
});

// Štítek stavu v Přípravě (2.16.0-dev.28): má-li úlohu (st.job), vede kliknutím na ni do Fronty nebo do Dokončených
HB_APP.component('hb-go-chip', {
  props: { st: { type: Object, required: true } },
  computed: { R() { return this.$root; } },
  template: `<button v-if="st.job" type="button" @click.stop="R.prepGo(st)" :title="R.prepGoTip(st)" :class="st.cls" class="hb-chip hb-chip-go" :data-prep-go="st.job">{{ st.label }}<span class="ico-box" v-html="R.ico('chevron-right', 'w-3 h-3')"></span></button>
    <span v-else :class="st.cls" class="hb-chip">{{ st.label }}</span>`
});

// Řádek pod stavem v Přípravě: text, nebo odkaz na úlohu (ln.go, 2.19.0-dev.4)
HB_APP.component('hb-prep-line', {
  props: { ln: { type: Object, required: true } },
  template: `<button v-if="ln.go" type="button" @click.stop="$root.prepGo(ln.go)" :title="ln.tip || ln.text" :class="ln.cls" class="block text-left underline decoration-dotted underline-offset-2 cursor-pointer hover:brightness-125" :data-prep-else="ln.go.job">{{ ln.text }}</button>
    <div v-else :class="ln.cls" :title="ln.text">{{ ln.text }}</div>`
});

// Odhad velikosti výsledku v Přípravě a editoru (2.20.0-dev.1): „≈ 9.1 GB“, podrobnosti v tooltipu
HB_APP.component('hb-est', {
  props: { e: { type: Object, default: null }, inline: Boolean },
  computed: { x() { return this.$root.prepEst(this.e); } },
  template: `<span v-if="x" :title="x.tip" class="font-sans whitespace-nowrap cursor-help" :class="[inline ? 'font-bold' : 'block mt-0.5', x.warn ? 'text-amber-300' : inline ? 'text-slate-200' : 'text-slate-500']" data-prep-est>{{ x.text }}<template v-if="x.warn"> · {{ $root.t('prep_est_warn') }}</template></span>`
});

// Pruh pod řádkem Přípravy, na kterém se právě pracuje (2.20.0-dev.17): postup přes celou šířku, bez údaje přejíždí, čekající je přerušovaný
HB_APP.component('hb-busy', {
  props: { b: { type: Object, required: true } },
  computed: { pct() { return this.b.f == null ? null : Math.max(2, Math.min(100, Math.round(this.b.f * 100))); } },
  template: `<div class="hb-busy" :class="!b.run ? 'is-wait' : pct == null ? 'is-any' : 'is-run'" :role="b.run ? 'progressbar' : null" :aria-valuenow="b.run ? pct : null" aria-valuemin="0" aria-valuemax="100" data-prep-busy><i v-if="b.run" :style="pct == null ? null : { width: pct + '%' }"></i></div>`
});

// Stopy celé série (2.20.0-dev.15): s = souhrn zvuku nebo titulků z prepTracksOf, lbl = popisek na telefonu
HB_APP.component('hb-trk-sum', {
  props: { s: { type: Object, default: null }, audio: Boolean, lbl: { type: String, default: '' } },
  template: `<div v-if="s" class="min-w-0" :data-prep-trk="audio ? 'audio' : 'subs'">
    <div class="flex flex-wrap items-center gap-1">
      <span v-if="lbl" class="text-[10px] text-slate-500 font-bold mr-0.5">{{ lbl }}</span>
      <span v-for="c in s.chips" :key="c.k" :title="c.tip" class="hb-tag hb-tag-trk" :class="[audio ? 'hb-tag-aud' : '', c.warn ? 'hb-tag-warn' : '']"><span class="hb-tag-main">{{ c.main }}</span><span v-if="c.sub" :class="audio ? 'hb-tag-sub' : 'hb-tag-flag'">{{ c.sub }}</span><span v-if="c.cnt" class="hb-tag-cnt">{{ c.cnt }}</span></span>
      <span v-if="s.rest" :title="s.restTip" class="hb-tag cursor-help">+{{ s.rest }}</span>
    </div>
    <button v-if="s.diff.length" type="button" class="text-[11px] mt-1 text-left cursor-help underline decoration-dotted underline-offset-2" :class="s.warn ? 'text-amber-300 font-bold' : 'text-slate-400'" data-hb-tip-rich :hbTip.prop="() => $root.prepTrkDiffTip(s)" :aria-label="$root.prepTrkDiffText(s)" @click.stop data-prep-trk-diff>{{ $root.prepTrkDiffText(s) }}</button>
    <div v-else class="text-[11px] text-slate-500 mt-1" data-prep-trk-same>{{ $root.t('prep_trk_same', s.total) }}</div>
  </div><span v-else-if="!lbl" class="text-slate-600">—</span>`
});

// Krátký štítek s vysvětlením po najetí myší / klepnutí (2.16.0-dev.28): n = { t, ico, tone, tip }, bez n nic
HB_APP.component('hb-note', {
  props: { n: { type: Object, default: null } },
  template: `<button v-if="n && n.tip" type="button" class="hb-chip cursor-help" :class="'hb-chip-' + n.tone" data-hb-tip-rich :hbTip.prop="() => ({ head: n.t, rows: [], note: n.tip })" :aria-label="n.t + ': ' + n.tip" @click.stop><span v-if="n.ico" class="ico-box" v-html="$root.ico(n.ico, 'w-3.5 h-3.5')"></span>{{ n.t }}</button><span v-else-if="n" class="hb-chip" :class="'hb-chip-' + n.tone">{{ n.t }}</span>`
});

HB_APP.component('hb-job-tech', {
  props: { job: { type: Object, required: true }, undo: Boolean, hist: Boolean },
  computed: {
    R() { return this.$root; },
    au() { return this.R.cardShowTechBadges || this.hist ? this.R.planAudioSum(this.job) : null; },
    su() { return this.R.cardShowTechBadges || this.hist ? this.R.planSubsSum(this.job) : null; },
    dev() { return this.R.jobEncDevice(this.job); },
    gr() { return this.R.cardShowTechBadges || this.hist ? this.R.jobGrainNote(this.job) : null; }
  },
  template: `<div class="hb-job-tech" :class="hist ? '!contents' : ''" data-job-tech>
    <span v-if="R.cardShowPreset && job.preset_name && !hist" :title="R.presetChipTip(job)" :class="(job.preset_mod || []).length ? 'cursor-help' : ''" class="hb-chip hb-chip-strong truncate" data-job-preset>{{ job.preset_name }}</span>
    <hb-note :n="gr" data-job-grain></hb-note>
    <button v-if="dev && !hist" type="button" @click="R.toggleEncFilter(dev)" :title="R.jobEncTip(job)" :class="dev === 'cpu' ? '' : '!text-slate-100 !border-slate-400'" class="hb-chip hb-chip-slate cursor-pointer hover:brightness-125"><span class="ico-box" v-html="R.ico(dev === 'cpu' ? 'cpu' : 'gpu', 'w-3.5 h-3.5')"></span><span>{{ R.encDevLabel(dev) }}</span></button>
    <template v-if="R.cardShowTechBadges && !hist"><span v-for="(b, i) in R.getTechBadges(job)" :key="'b' + i" class="hb-tag font-mono">{{ b }}</span></template>
    <button v-if="au" type="button" class="hb-plan" :class="au.n ? '' : 'is-none'" data-hb-tip-rich :hbTip.prop="() => R.planTip(job, 'a')" :aria-label="R.t('plan_tip_audio', au.n) + (au.best ? ', ' + au.best : '')" @click.stop data-plan-audio><span class="ico-box" v-html="R.ico('audio', 'w-3.5 h-3.5')"></span><b>{{ au.n }}</b><span v-if="au.best" class="hb-plan-x">{{ au.best }}</span></button>
    <button v-if="su" type="button" class="hb-plan hb-plan-s" :class="su.n ? '' : 'is-none'" data-hb-tip-rich :hbTip.prop="() => R.planTip(job, 's')" :aria-label="R.t('plan_tip_subs', su.n)" @click.stop data-plan-subs><span class="ico-box" v-html="R.ico('subs', 'w-3.5 h-3.5')"></span><b>{{ su.n }}</b></button>
    <span v-if="job.burned_subs > 0" :title="R.t(R.state.settings?.burn_in_subs === 'separate' ? 'q_burn_tip_separate' : 'q_burn_tip_respect')" :class="R.state.settings?.burn_in_subs === 'separate' ? 'bg-slate-800 border-slate-600 text-slate-300 line-through' : 'bg-slate-800 border-slate-400 text-white'" class="hb-chip cursor-help">Burn-in</span>
    <template v-if="!hist">
      <span v-if="job.premux_applied || job.premux_status === 'OK'" class="hb-chip hb-chip-slate">{{ R.t('premux_ok') }}</span>
      <span v-else-if="job.premux_status === 'FALLBACK' && !R.jobDevs(job).some(d => d.pm)" class="hb-chip hb-chip-amber">{{ R.t('premux_fallback') }}</span>
      <span v-else-if="job.premux_status === 'OFF' && job.is_disc_source && job.status !== 'WAITING' && !R.jobDevs(job).some(d => d.pm)" class="hb-tag font-mono">{{ R.t('premux_off') }}</span>
      <span v-if="job.is_net_fallback" @mouseenter="R.showNetFallbackTip($event, job)" @mouseleave="R.hideNetFallbackTip()" class="hb-chip hb-chip-sky font-mono cursor-help transition">{{ R.t('direct_net_io_badge') }}</span>
    </template>
    <button v-if="hist && R.planDiffers(job)" type="button" class="hb-chip hb-chip-amber cursor-help" data-hb-tip-rich :hbTip.prop="() => R.planTip(job, 'd')" @click.stop data-plan-differs><span class="ico-box" v-html="R.ico('alert', 'w-3 h-3')"></span>{{ R.t('plan_differs') }}</button>
    <span v-for="d in R.jobDevs(job)" :key="d.k" class="hb-dev" :class="d.info ? 'is-info' : ''" :title="d.tip" data-job-dev><span class="ico-box" v-html="R.ico(d.ob ? d.ob.ico : 'alert', 'w-3 h-3')"></span>{{ d.pm && !hist ? R.t('premux_fallback') + ': ' : '' }}{{ d.short }}</span>
    <span v-if="job.no_premux && !hist" class="hb-dev" :title="R.t('q_no_premux_tip')" data-job-no-premux><span class="ico-box" v-html="R.ico('pencil', 'w-3 h-3')"></span>{{ R.t('q_no_premux') }}<button v-if="undo && (job.status === 'WAITING' || job.status === 'PAUSED')" type="button" @click="R.jobNoPremux(job, false)" class="hb-link ml-1">{{ R.t('q_no_premux_undo') }}</button></span>
  </div>`
});

for (const [name, render] of Object.entries(window.HB_RENDER || {})) {                 // totéž pro součásti
  const c = name && HB_APP.component(name);
  if (c) c.render = render;
}
// Na stav, který se stahuje už od začátku stránky, chvilku počkat: stránka se pak kreslí jednou a rovnou s frontou (2.20.0-dev.18). Když Manager
// nestíhá, ukáže se prázdná a fronta se doplní.
Promise.race([window.HB_STATE0 || null, new Promise(done => setTimeout(done, 500))]).then(d => {
  if (d) { window.HB_STATE1 = d; window.HB_STATE0 = null; }
  HB_APP.mount('#app');
});

// ==============================================================================
// POPISKY TLAČÍTEK „T / L“ – jedna sdílená funkce pro celou aplikaci (vybráno autorem 2026-11-18 po testu variant
// A / B / C / D; ostatní varianty odstraněny). V kontejneru data-hb-pop="start|end" se po krátkém podržení myši
// nad tlačítkem (nebo pod ním v hlavičce) vysune popisek spojený s tlačítkem jedním obrysem:
//  - tlačítka v řadě se nikdy nehýbou, kreslí se SVG v <body> (position: fixed, pointer-events: none) → myš
//    i kliknutí vždy patří tlačítku, které je fyzicky pod ní,
//  - popisek je vycentrovaný (tvar T), nepřesáhne začátek skupiny (start = levý okraj prvního tlačítka,
//    end = pravý okraj posledního) – u kraje má tvar L; delší přesáhne jen na volnou stranu, nikdy mimo okno,
//  - barva výplně, obrysu, textu i průhlednost (pulz potvrzení) průběžně sledují tlačítko,
//  - animace: vysunutí ~180 ms (nejdřív ven, pak do stran, text naposled), zavření stejnou cestou zpět,
//  - potvrzovací stav (.is-active / .is-confirm) drží popisek (text se obnovuje),
//  - stisk tlačítka: celý tvar (popisek + krček + tlačítko) se zesvětlí najednou, barvy se během stisku sledují
//    každý snímek → popisek a tlačítko vždy vypadají jako jeden předmět (2.12.2),
//  - „omezit animace“ (Windows: Efekty animace vypnuté, Vzdálená plocha) → popisek se ukáže hned bez pohybu (2.12.2),
//  - dotyk → vypnuto (platí obyčejné vysunutí textu z CSS s krátkou prodlevou).
// ==============================================================================
(function initHbPop() {
  const LABEL_SEL = '.hb-btn-expand, .bulk-stop-expand, .kofi-hover-label';
  const OPEN_DELAY_MS = 150, NEXT_DELAY_MS = 50, CLOSE_DELAY_MS = 90;
  const SVGNS = 'http://www.w3.org/2000/svg';
  const T_R = 8, T_F = 8, T_CH = 26, T_PAD = 12, T_OPEN = 180, T_CLOSE = 130, T_EDGE = 6, T_GAP = 4;
  const root = document.documentElement;
  const mqMotion = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
  const mqMouse = window.matchMedia ? window.matchMedia('(hover: hover) and (pointer: fine)') : null;
  const layers = new Map();          // tlačítko -> stav popisku
  let lastTs = 0, openTimer = null;
  // jen myš; „omezit animace“ už popisky nevypíná – ukážou se hned, bez pohybu (dřív se text vysouval do strany a tlačítka „utíkala“)
  const enabled = () => (!mqMouse || mqMouse.matches);
  const reducedMotion = () => !!(mqMotion && mqMotion.matches);
  const labelOf = (g) => g.querySelector(LABEL_SEL);
  const isHeld = (g) => { const l = labelOf(g); return !!l && (l.classList.contains('is-active') || l.classList.contains('is-confirm')); };
  const tEase = (x) => 1 - Math.pow(1 - x, 3);
  const transparent = (col) => /rgba\(0, 0, 0, 0\)|transparent/.test(col);
  const parseCol = (cs) => {
    const s = String(cs || '');
    const h = s.match(/^#([0-9a-f]{6})$/i);
    if (h) { const n = parseInt(h[1], 16); return { r: n >> 16, g: (n >> 8) & 255, b: n & 255, a: 1 }; }
    const m = s.match(/rgba?\(([^)]+)\)/); if (!m) return null; const p = m[1].split(',').map(x => parseFloat(x)); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
  };
  // barva „col“ viděná s průhledností a nad pozadím „bg“ (obojí jako text barvy) → neprůhledná barva
  const mixCol = (col, bg, a) => {
    const c = parseCol(col), b = parseCol(bg);
    if (!c || !b) return col;
    return `rgb(${Math.round(c.r * a + b.r * (1 - a))}, ${Math.round(c.g * a + b.g * (1 - a))}, ${Math.round(c.b * a + b.b * (1 - a))})`;
  };
  // poloprůhledné pozadí „složené“ s pozadím předků na neprůhlednou barvu (bez světlých / tmavých švů na spojích)
  const solidBg = (el) => {
    const chain = [];
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) { const c = parseCol(getComputedStyle(n).backgroundColor); if (c && c.a > 0) { chain.push(c); if (c.a >= 1) break; } }
    let acc = { r: 2, g: 6, b: 23 };   // slate-950 – pozadí stránky
    for (let i = chain.length - 1; i >= 0; i--) { const c = chain[i]; acc = { r: c.r * c.a + acc.r * (1 - c.a), g: c.g * c.a + acc.g * (1 - c.a), b: c.b * c.a + acc.b * (1 - c.a) }; }
    return `rgb(${Math.round(acc.r)}, ${Math.round(acc.g)}, ${Math.round(acc.b)})`;
  };

  function tPaths(bw, bh, eL, eR, ch, rb, gap) {
    // tvar „popisek nahoře“ (pro „dole“ se zrcadlí transformací); 0,0 = levý horní roh popisku
    // vrací [výplň popisku + přechodů + „krčku“ (zasahuje 1 px do tlačítka), obrys celého tvaru vč. boků a spodku tlačítka]
    // gap = krček mezi popiskem a tlačítkem → popisek nesedí přímo na sousedních tlačítkách, je mezi nimi malá mezera
    const bx = eL, cw = eL + bw + eR, H = ch + gap + bh, mn = Math.min(T_R, ch / 2);
    const fL = Math.max(0, Math.min(T_F, eL - mn)), fR = Math.max(0, Math.min(T_F, eR - mn));
    let fill = `M ${mn},0 H ${cw - mn} Q ${cw},0 ${cw},${mn}`;
    fill += eR > 0.5 ? ` V ${ch - mn} Q ${cw},${ch} ${cw - mn},${ch} H ${bx + bw + fR} Q ${bx + bw},${ch} ${bx + bw},${ch + fR} L ${bx + bw - 1},${ch + fR} V ${ch + gap + 1}` : ` V ${ch + gap + 1}`;
    fill += eL > 0.5 ? ` H ${bx + 1} V ${ch + fL} L ${bx},${ch + fL} Q ${bx},${ch} ${bx - fL},${ch} H ${mn} Q 0,${ch} 0,${ch - mn}` : ` H ${bx}`;
    fill += ` V ${mn} Q 0,0 ${mn},0 Z`;
    let line = `M ${mn},0 H ${cw - mn} Q ${cw},0 ${cw},${mn}`;
    line += eR > 0.5 ? ` V ${ch - mn} Q ${cw},${ch} ${cw - mn},${ch} H ${bx + bw + fR} Q ${bx + bw},${ch} ${bx + bw},${ch + fR}` : '';
    line += ` V ${H - rb} Q ${bx + bw},${H} ${bx + bw - rb},${H} H ${bx + rb} Q ${bx},${H} ${bx},${H - rb}`;
    line += eL > 0.5 ? ` V ${ch + fL} Q ${bx},${ch} ${bx - fL},${ch} H ${mn} Q 0,${ch} 0,${ch - mn}` : '';
    line += ` V ${mn} Q 0,0 ${mn},0 Z`;
    return [fill, line];
  }

  function build(g) {
    const box = g.closest('[data-hb-pop]');
    const l = labelOf(g);
    if (!box || !l) return null;
    const text = (l.textContent || '').trim();
    if (!text) return null;
    const end = box.getAttribute('data-hb-pop') === 'end';
    const gr = g.getBoundingClientRect();
    const down = !!g.closest('header') || gr.top < T_CH + T_GAP + 12;
    const gs = getComputedStyle(g);
    const bw = gr.width, bh = gr.height, bx0 = gr.left;
    const rb = Math.min(bh / 2, parseFloat(down ? gs.borderTopLeftRadius : gs.borderBottomLeftRadius) || 8);
    // hranice skupiny = od prvního po poslední tlačítko s popiskem (jinak celý kontejner)
    const btns = Array.from(box.querySelectorAll('.group')).filter(x => labelOf(x) && x.offsetParent !== null && !x.classList.contains('hb-pop-skip'));
    let gL, gR;
    if (btns.length > 1) { gL = Math.min(...btns.map(x => x.getBoundingClientRect().left)); gR = Math.max(...btns.map(x => x.getBoundingClientRect().right)); }
    else { const brc = box.getBoundingClientRect(); gL = brc.left; gR = brc.right; }
    const capEl = document.createElement('div');
    capEl.className = 'hb-t-cap';
    capEl.textContent = text;
    capEl.style.color = gs.color;
    document.body.appendChild(capEl);
    const tw = capEl.getBoundingClientRect().width;
    // krátký popisek aspoň tak široký, aby se po obou stranách vešel roh + zaoblený přechod → souměrné T
    const cw = Math.max(tw + 2 * T_PAD, bw + 2 * (T_F + T_R));
    let cx = bx0 + bw / 2 - cw / 2;
    if (end) cx = Math.min(cx, gR - cw); else cx = Math.max(cx, gL);
    cx = Math.max(T_EDGE, Math.min(window.innerWidth - T_EDGE - cw, cx));
    cx = Math.min(cx, bx0); if (cx + cw < bx0 + bw) cx = bx0 + bw - cw;
    let eL = Math.max(0, bx0 - cx), eR = Math.max(0, cx + cw - (bx0 + bw));
    if (eL > 0 && eL < T_F + T_R) { eR += eL; eL = 0; }      // malé přesahy → rovná hrana (L)
    if (eR > 0 && eR < T_F + T_R) { eL += eR; eR = 0; }

    // tlačítko po dobu popisku: bez vlastního rámečku, stínu a prolínání, rovné rohy na spojené straně (rozměry beze změny)
    const rk1 = down ? 'borderBottomLeftRadius' : 'borderTopLeftRadius', rk2 = down ? 'borderBottomRightRadius' : 'borderTopRightRadius';
    const saved = { bc: g.style.borderColor, r1: g.style[rk1], r2: g.style[rk2], tr: g.style.transition, bs: g.style.boxShadow };
    g.style.transition = 'none'; g.style.boxShadow = 'none'; g.style.borderColor = 'transparent';
    g.style[rk1] = '0'; g.style[rk2] = '0';
    const restore = () => { g.style.transition = saved.tr; g.style.boxShadow = saved.bs; g.style.borderColor = saved.bc; g.style[rk1] = saved.r1; g.style[rk2] = saved.r2; };

    const svg = document.createElementNS(SVGNS, 'svg');
    svg.setAttribute('class', 'hb-t-shape');
    svg.setAttribute('aria-hidden', 'true');
    const grp = document.createElementNS(SVGNS, 'g');
    const pf = document.createElementNS(SVGNS, 'path'), ps = document.createElementNS(SVGNS, 'path');
    pf.setAttribute('stroke', 'none'); ps.setAttribute('fill', 'none'); ps.setAttribute('stroke-width', '1');
    grp.appendChild(pf); grp.appendChild(ps); svg.appendChild(grp);
    document.body.appendChild(svg);

    // barvy tlačítka: rámeček čteme jen při prvním vykreslení nebo změně třídy tlačítka (žádný 60fps reflow)
    let lastCls = '', cachedStroke = '#334155', cachedHasAnim = false;
    const sync = (forceBorder) => {
      const cs = getComputedStyle(g);
      const f = transparent(cs.backgroundColor) ? solidBg(g.parentElement) : solidBg(g);
      const curCls = g.className || '';
      if (forceBorder || curCls !== lastCls) {
        lastCls = curCls;
        g.style.borderColor = saved.bc;
        const bcs = getComputedStyle(g);
        let s = parseFloat(bcs.borderTopWidth) > 0 && !transparent(bcs.borderTopColor) ? bcs.borderTopColor : (transparent(cs.backgroundColor) ? '#334155' : f);
        g.style.borderColor = 'transparent';
        const fc = parseCol(f), sc = parseCol(s);
        if (fc && sc && Math.abs(fc.r - sc.r) + Math.abs(fc.g - sc.g) + Math.abs(fc.b - sc.b) < 60) {
          s = `rgb(${Math.round(fc.r + (255 - fc.r) * 0.4)}, ${Math.round(fc.g + (255 - fc.g) * 0.4)}, ${Math.round(fc.b + (255 - fc.b) * 0.4)})`;
        }
        cachedStroke = s;
        cachedHasAnim = Boolean(cs.animationName && cs.animationName !== 'none');
      }
      // Průhlednost tlačítka (pulzující potvrzení „Stop?“ = hb-sync-pulse, zakázané tlačítko) se NEpřenáší na obrys
      // průhledností: tvar s tlačítkem se o 1 px překrývá (jinak by mezi nimi prosvítala vlasová mezera) a dvě
      // poloprůhledné vrstvy přes sebe dávaly viditelnou dělicí čáru (hlášení autora 2.12.3). Místo toho se barvy
      // výplně, obrysu i textu předem smíchají s pozadím a obrys zůstává neprůhledný → v překryvu je přesně
      // stejná barva jako průhledné tlačítko nad pozadím.
      const opRaw = parseFloat(cs.opacity);
      const op = isNaN(opRaw) ? 1 : Math.max(0, Math.min(1, opRaw));
      // Jas tlačítka (pulz hbBtnPulse u potvrzení „Stop?“ apod., stisk .hb-pop-pressed) → stejný na obrysu i textu.
      // Pulz jasem místo průhlednosti: průhledné tlačítko nad přechodovým pozadím karty (běžící úlohy) se předem
      // smíchanou barvou napodobit nedalo → šev mezi popiskem a tlačítkem (hlášení autora 2.14.0-dev.14).
      const flt = (cs.filter && cs.filter !== 'none') ? cs.filter : '';
      if (svg.style.filter !== flt) svg.style.filter = flt;
      if (capEl.style.filter !== flt) capEl.style.filter = flt;
      let fOut = f, sOut = cachedStroke, tOut = cs.color;
      if (op < 0.999) {
        const back = solidBg(g.parentElement);
        fOut = mixCol(f, back, op); sOut = mixCol(cachedStroke, back, op); tOut = mixCol(cs.color, back, op);
      }
      if (pf.getAttribute('fill') !== fOut) pf.setAttribute('fill', fOut);
      if (ps.getAttribute('stroke') !== sOut) ps.setAttribute('stroke', sOut);
      if (capEl.style.color !== tOut) capEl.style.color = tOut;
      return 1;
    };

    const instant = reducedMotion();
    const st = { svg, cap: capEl, text, raf: 0, praf: 0, closing: false, p: 0, sync: null };
    const draw = (p) => {
      const pv = tEase(Math.min(1, p / 0.45)), ph = tEase(Math.max(0, (p - 0.2) / 0.8));
      const gp = T_GAP * pv;
      const ch = 4 + (T_CH - 4) * pv, lx = eL * ph, rx = eR * ph, w = lx + bw + rx, H = ch + gp + bh;
      const [df, ds] = tPaths(bw, bh, lx, rx, ch, rb, gp);
      svg.setAttribute('width', w + 2); svg.setAttribute('height', H + 2); svg.setAttribute('viewBox', `-1 -1 ${w + 2} ${H + 2}`);
      grp.setAttribute('transform', down ? `translate(0 ${H}) scale(1 -1)` : '');
      svg.style.left = (bx0 - lx - 1) + 'px';
      svg.style.top = ((down ? gr.top : gr.top - ch - gp) - 1) + 'px';
      pf.setAttribute('d', df); ps.setAttribute('d', ds);
      capEl.style.left = (bx0 - eL + (eL + bw + eR - tw) / 2) + 'px';
      capEl.style.top = ((down ? gr.bottom + gp : gr.top - ch - gp) + (ch - capEl.offsetHeight) / 2) + 'px';
    };
    const finish = () => {
      if (st.raf) { cancelAnimationFrame(st.raf); st.raf = 0; }
      if (st.praf) { cancelAnimationFrame(st.praf); st.praf = 0; }
      svg.remove(); capEl.remove(); g.classList.remove('hb-pop-pressed'); restore();
    };
    let t0 = performance.now(), pStart = 0, lastP = -1;
    const applyOpacity = (p, op) => {
      svg.style.opacity = op.toFixed(3);
      capEl.style.opacity = (Math.max(0, (p - 0.55) / 0.45) * op).toFixed(3);
    };
    st.sync = () => {
      if (!g.isConnected) { finish(); return; }
      applyOpacity(st.p, sync(false));
    };
    const step = (now) => {
      st.raf = 0;
      if (!g.isConnected) { finish(); return; }
      let p;
      const dt = Math.max(0, now - t0);      // čas snímku může být i starší než t0 (vytížený počítač) – tvar by měl zápornou výšku
      if (st.closing) {
        p = Math.max(0, pStart * (1 - dt / T_CLOSE));
        if (p <= 0) { finish(); return; }
      } else {
        p = instant ? 1 : Math.min(1, dt / T_OPEN);
      }
      st.p = p;
      if (p !== lastP) { draw(p); lastP = p; }
      applyOpacity(p, sync(lastP === 0));
      // Po dokončení otevření zastavit 60fps smyčku u statických tlačítek (běží jen při animaci nebo pulzu)
      if (st.closing || p < 1 || cachedHasAnim) {
        st.raf = requestAnimationFrame(step);
      }
    };
    // stisk: krátce sledovat barvy tlačítka každý snímek (jinak by se popisek přebarvil až za 250 ms)
    let pulseUntil = 0;
    const pulseStep = () => {
      st.praf = 0;
      if (!g.isConnected) { finish(); return; }
      applyOpacity(st.p, sync(false));
      if (performance.now() < pulseUntil || g.matches(':active')) st.praf = requestAnimationFrame(pulseStep);
    };
    st.pulse = (ms) => {
      pulseUntil = Math.max(pulseUntil, performance.now() + ms);
      if (!st.praf) st.praf = requestAnimationFrame(pulseStep);
    };
    st.press = (on) => {
      g.classList.toggle('hb-pop-pressed', on);
      svg.classList.toggle('hb-pop-pressed', on);
      capEl.classList.toggle('hb-pop-pressed', on);
      st.pulse(250);
    };
    st.close = (immediate) => {
      if (immediate || instant) { finish(); return; }
      if (st.closing) return;
      st.closing = true; pStart = st.p; t0 = performance.now();
      if (!st.raf) st.raf = requestAnimationFrame(step);
    };
    sync(true);
    st.raf = requestAnimationFrame(step);
    return st;
  }

  function show(g) {
    hide(g, true);
    let st = null;
    try { st = build(g); } catch (err) { console.warn('[hb-pop] popisek se nepodařilo vytvořit', err, g); }
    if (st) { layers.set(g, st); lastTs = Date.now(); }
  }
  function hide(g, immediate) {
    const st = layers.get(g);
    if (!st) return;
    layers.delete(g);
    st.close(immediate);          // zavření stejnou cestou zpět (barvy dál sledují tlačítko), pak úklid
  }
  // Držený popisek (potvrzení „Opravdu zastavit?“ apod.) zůstává, dokud potvrzení trvá – ale ne přes popisek
  // sousedního tlačítka ve stejné skupině: najetím na souseda se dočasně schová a po odjetí myši se vrátí
  // (dřív se oba popisky vykreslily přes sebe – hlášení autora 2.12.3).
  const sameBox = (a, b) => !!a && !!b && a.closest('[data-hb-pop]') === b.closest('[data-hb-pop]');
  const siblingHovered = (g) => {
    const box = g.closest('[data-hb-pop]');
    const h = box ? Array.from(box.querySelectorAll('.group:hover')).find(x => x !== g && labelOf(x) && !x.classList.contains('hb-pop-skip') && pointerIn(x)) : null;
    return !!h;
  };
  const hideOthers = (keep) => layers.forEach((_, og) => { if (og !== keep && (!isHeld(og) || sameBox(og, keep))) hide(og); });
  // Je myš opravdu nad tlačítkem? Chrome umí nechat :hover „viset“ na prvku, když se pod stojící myší překreslí
  // stránka (např. po smazání workeru se odebere jeho karta a přepočítá hlavička) nebo když myš opustí okno –
  // popisek pak zůstal ukázaný bez kurzoru (hlášení autora 2.13.0). Proto se :hover ověřuje i poslední polohou myši.
  let lastPt = null;
  const trackPt = (e) => { if (e.pointerType === 'mouse') lastPt = { x: e.clientX, y: e.clientY }; };
  const pointerIn = (g) => {
    if (!g.matches(':hover') || !lastPt) return false;
    const r = g.getBoundingClientRect();
    return lastPt.x >= r.left - 1 && lastPt.x <= r.right + 1 && lastPt.y >= r.top - 1 && lastPt.y <= r.bottom + 1;
  };
  const hideUnheld = () => layers.forEach((_, g) => { if (!isHeld(g)) hide(g); });
  document.addEventListener('pointermove', trackPt, { passive: true, capture: true });
  root.addEventListener('pointerleave', (e) => { if (e.pointerType === 'mouse') { lastPt = null; hideUnheld(); } }, { passive: true });
  window.addEventListener('blur', () => { lastPt = null; hideUnheld(); });
  const sync = () => { root.classList.toggle('hb-pop-on', enabled()); if (!root.classList.contains('hb-pop-on')) layers.forEach((_, g) => hide(g, true)); };
  sync();
  [mqMotion, mqMouse].forEach(mq => { try { mq && mq.addEventListener('change', sync); } catch (e) {} });

  document.addEventListener('pointerover', (e) => {
    trackPt(e);
    if (e.pointerType !== 'mouse' || !root.classList.contains('hb-pop-on')) return;
    const g = e.target.closest ? e.target.closest('[data-hb-pop] .group') : null;
    if (!g || !labelOf(g) || g.classList.contains('hb-pop-skip')) return;
    clearTimeout(openTimer);
    const quick = layers.size > 0 || Date.now() - lastTs < 350;
    if (quick) hideOthers(g);                      // přejetí na souseda: starý popisek hned zajíždí
    openTimer = setTimeout(() => { hideOthers(g); if (pointerIn(g) && !layers.has(g)) show(g); }, quick ? NEXT_DELAY_MS : OPEN_DELAY_MS);
  }, { passive: true });
  document.addEventListener('pointerout', (e) => {
    if (e.pointerType !== 'mouse') return;
    const g = e.target.closest ? e.target.closest('[data-hb-pop] .group') : null;
    if (!g || (e.relatedTarget && g.contains(e.relatedTarget))) return;
    clearTimeout(openTimer);
    setTimeout(() => { if (!pointerIn(g) && !isHeld(g)) hide(g); }, CLOSE_DELAY_MS);
  }, { passive: true });
  // stisk tlačítka s popiskem: celý tvar se zesvětlí najednou (CSS .hb-pop-pressed na tlačítku, obrysu i textu)
  let pressedG = null;
  const releasePress = () => { if (pressedG) { const st = layers.get(pressedG); if (st && st.press) st.press(false); pressedG = null; } };
  document.addEventListener('pointerdown', (e) => {
    trackPt(e);
    if (e.pointerType !== 'mouse' || e.button !== 0 || !root.classList.contains('hb-pop-on')) return;
    const g = e.target.closest ? e.target.closest('[data-hb-pop] .group') : null;
    const st = g ? layers.get(g) : null;
    if (!st || !st.press || g.disabled || g.classList.contains('is-locked')) return;
    releasePress();
    pressedG = g;
    st.press(true);
  }, { passive: true, capture: true });
  ['pointerup', 'pointercancel', 'blur'].forEach(ev => window.addEventListener(ev, releasePress, { passive: true, capture: true }));
  // kliknutí (např. první klik na Stop → potvrzení): popisek hned obnovit s potvrzovacím textem
  document.addEventListener('click', (e) => {
    if (!root.classList.contains('hb-pop-on')) return;
    const g = e.target.closest ? e.target.closest('[data-hb-pop] .group') : null;
    if (!g || !labelOf(g) || g.classList.contains('hb-pop-skip')) return;
    clearTimeout(openTimer);
    if (e.clientX || e.clientY) lastPt = { x: e.clientX, y: e.clientY };   // klik bez pohybu myši (např. po návratu do okna)
    setTimeout(() => { if (g.isConnected && (pointerIn(g) || isHeld(g))) show(g); }, 40);
  }, true);
  // posun stránky / změna okna: popisky s position: fixed by se rozjely → zavřít (při dalším pohybu se ukážou znovu)
  window.addEventListener('scroll', (e) => {
    const t = e.target;
    layers.forEach((_, g) => { if (t === document || t === document.documentElement || (t && t.contains && t.contains(g))) hide(g, true); });
  }, { passive: true, capture: true });
  window.addEventListener('resize', () => layers.forEach((_, g) => hide(g, true)));
  // průběžně: potvrzení vzniklo bez myši, změnil se text, tlačítko zmizelo, potvrzení skončilo (na skryté záložce nic nedělá)
  setInterval(() => {
    if (document.hidden || !root.classList.contains('hb-pop-on')) return;
    document.querySelectorAll('[data-hb-pop] .hb-btn-expand.is-active, [data-hb-pop] .bulk-stop-expand.is-confirm').forEach(l => {
      const g = l.closest('.group');
      if (g && !layers.has(g) && !siblingHovered(g)) show(g);
    });
    layers.forEach((st, g) => {
      if (!g.isConnected) { hide(g, true); return; }
      if (isHeld(g) && siblingHovered(g)) { hide(g); return; }
      if (!pointerIn(g) && !isHeld(g)) { hide(g); return; }
      const txt = (labelOf(g)?.textContent || '').trim();
      if (txt !== st.text) { show(g); return; }
      if (!st.raf && st.sync) st.sync();
    });
  }, 250);
})();
