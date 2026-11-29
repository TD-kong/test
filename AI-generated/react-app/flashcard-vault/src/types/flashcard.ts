export type CardStatus = 'new' | 'learning' | 'mastered';
export interface Deck { id:string; user_id:string|null; name:string; description:string; color:string; created_at:string; updated_at:string; deleted_at?:string|null; }
export interface Card { id:string; user_id:string|null; deck_id:string; front:string; back:string; example:string; tags:string[]; status:CardStatus; review_count:number; correct_count:number; last_reviewed_at:string|null; next_review_at:string|null; created_at:string; updated_at:string; deleted_at?:string|null; }
export interface PendingMutation { entity:'deck'|'card'; operation:'upsert'|'delete'; payload:Deck|Card|string; timestamp:number; }
export interface VaultData { decks:Deck[]; cards:Card[]; }
