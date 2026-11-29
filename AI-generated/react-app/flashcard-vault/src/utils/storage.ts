import type {VaultData,PendingMutation} from '../types/flashcard';
const DATA_KEY='flashcard-vault-data-v1', QUEUE_KEY='flashcard-vault-queue-v1';
export function readData():VaultData {try{const raw=localStorage.getItem(DATA_KEY);if(raw){const v=JSON.parse(raw) as VaultData;if(Array.isArray(v.decks)&&Array.isArray(v.cards))return v;}}catch{}return {decks:[],cards:[]};}
export function writeData(data:VaultData):boolean {try{localStorage.setItem(DATA_KEY,JSON.stringify(data));return true;}catch(e){if(e instanceof DOMException&&e.name==='QuotaExceededError'){try{const compact={decks:data.decks.filter(x=>!x.deleted_at),cards:data.cards.filter(x=>!x.deleted_at)};localStorage.setItem(DATA_KEY,JSON.stringify(compact));return true;}catch{}}return false;}}
export function readQueue():PendingMutation[]{try{return JSON.parse(localStorage.getItem(QUEUE_KEY)||'[]') as PendingMutation[]}catch{return[]}}
export function writeQueue(q:PendingMutation[]):void{try{localStorage.setItem(QUEUE_KEY,JSON.stringify(q));}catch{}}
