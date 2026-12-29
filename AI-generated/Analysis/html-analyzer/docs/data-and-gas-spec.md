# Data and GAS
A record contains id, timestamps, summary, headings, links, media, metaItems, tagStats, audit and a short source excerpt. Full HTML is not stored. Default history limit is 50.

JSON format: `{schemaVersion, exportedAt, records}`. CSV is RFC 4180 quoted, CRLF separated and UTF-8 BOM prefixed; cells beginning `= + - @ TAB CR` are prefixed with apostrophe. ZIP is uncompressed Store format with CRC32 and contains JSON, CSV and Markdown.

GAS client GET uses `?action=list&token=...`; POST uses `text/plain;charset=utf-8` JSON to avoid preflight. Example Code.gs:
```javascript
const SHEET_ID='YOUR_SPREADSHEET_ID', TOKEN='CHANGE_ME';
function sheet_(){const s=SpreadsheetApp.openById(SHEET_ID);let t=s.getSheetByName('records');if(!t){t=s.insertSheet('records');t.appendRow(['id','updatedAt','json']);}return t;}
function out_(v){return ContentService.createTextOutput(JSON.stringify(v)).setMimeType(ContentService.MimeType.JSON);}
function doGet(e){if(e.parameter.token!==TOKEN)return out_({ok:false,error:'unauthorized'});return out_({ok:true,records:sheet_().getDataRange().getValues().slice(1).map(r=>JSON.parse(r[2]))});}
function doPost(e){try{const p=JSON.parse(e.postData.contents);if(p.token!==TOKEN)return out_({ok:false,error:'unauthorized'});const t=sheet_(),rows=t.getDataRange().getValues();if(p.action==='upsert'&&p.record){const i=rows.findIndex((r,n)=>n>0&&r[0]===p.record.id),row=[p.record.id,p.record.updatedAt,JSON.stringify(p.record)];if(i<0)t.appendRow(row);else t.getRange(i+1,1,1,3).setValues([row]);}return out_({ok:true});}catch(x){return out_({ok:false,error:String(x)});}}
```
Set the GAS web app deployment access and token policy deliberately. A token stored in browser JavaScript is not strong authentication.
