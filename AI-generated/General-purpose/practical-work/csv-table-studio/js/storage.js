const KEY="csv-table-studio-state-v1";function saveState(state){try{localStorage.setItem(KEY,JSON.stringify(state));return true;}catch(e){return false;}}function loadState(){try{const s=localStorage.getItem(KEY);return s?JSON.parse(s):null;}catch(e){return null;}}function clearState(){localStorage.removeItem(KEY);}
window.CSVStorage={saveState,loadState,clearState};
