export interface Word { word: string; start: number; end: number }
export interface Cue { text: string; startMs: number; endMs: number }
export function wordCues(words: readonly Word[]): Cue[];
export function toSrt(words: readonly Word[]): string;
export function toWebVtt(words: readonly Word[]): string;
