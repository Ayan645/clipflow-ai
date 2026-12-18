export interface Word { word: string; start: number; end: number }
export interface Clip {
  id: number;
  source_id: number;
  title: string;
  render_status: string;
  review_status: string;
  rendered_duration_sec: number | null;
  captions_override: Word[] | null;
}
export interface ClipDetail extends Clip {
  source_title: string;
  source_words: Word[];
}
export interface Job {
  id: number;
  job_type: string;
  status: string;
  progress_pct: number;
  error_message: string | null;
}
export interface Moment {
  id: number;
  source_id: number;
  start_sec: number;
  end_sec: number;
  suggested_title: string;
  status: string;
}
export class ClipFlowError extends Error {
  constructor(status: number, message: string);
  status: number;
}
export interface Client {
  health(): Promise<{ status: string; service: string }>;
  clips(): Promise<Clip[]>;
  clip(id: number): Promise<ClipDetail>;
  jobs(): Promise<Job[]>;
  job(id: number): Promise<Job>;
  moments(filters?: { sourceId?: number; campaignId?: number }): Promise<Moment[]>;
}
export function createClient(options?: { baseUrl?: string; timeoutMs?: number }): Client;
