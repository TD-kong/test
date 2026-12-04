const fallback={upload:"↑",download:"↓",search:"⌕",plus:"+",trash:"⌫",edit:"✎",undo:"↶",redo:"↷",sun:"☼",moon:"◐",help:"?",table:"▦",cards:"▤",copy:"▣",close:"×"};function icon(name){return fallback[name]||"•";}function refreshIcons(){if(window.lucide&&window.lucide.createIcons)window.lucide.createIcons();}
window.CSVIcons={icon,refreshIcons};
