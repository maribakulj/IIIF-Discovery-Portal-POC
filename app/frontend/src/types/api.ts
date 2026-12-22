import type { NormalizedItem } from './normalized'

export interface PartialFailure {
  source: string
  status: 'degraded' | 'error'
  error: string | null
}

export interface SearchFiltersPayload {
  has_iiif_manifest?: boolean | null
  object_type?: string[] | null
  languages?: string[] | null
}

export interface SearchRequest {
  query: string
  sources?: string[]
  filters: SearchFiltersPayload
  page: number
  page_size: number
}

export interface SearchResponse {
  query: string
  page: number
  page_size: number
  total_estimated: number
  has_next_page: boolean
  results: NormalizedItem[]
  sources_used: string[]
  partial_failures: PartialFailure[]
  duration_ms: number
}

export interface SourceCapabilities {
  search: boolean
  get_item: boolean
  resolve_manifest: boolean
}

export interface SourceDescriptor {
  name: string
  label: string
  source_type: string
  capabilities: SourceCapabilities
  healthy: boolean
  notes: string | null
}

export interface SourcesResponse {
  sources: SourceDescriptor[]
}

export interface ApiError {
  error: string
  details: string | null
}

export interface ImportRequest {
  url: string
}

export interface ImportResponse {
  detected_source: string | null
  record_url: string | null
  manifest_url: string | null
  manifest_status: 'verified' | 'unverified' | 'invalid' | null
  canvas_count: number | null
  message: string | null
  item: NormalizedItem | null
}
