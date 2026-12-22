import { create } from 'zustand'

import type { NormalizedItem } from '../types/normalized'
import type { PartialFailure } from '../types/api'
import type { SearchFilters } from '../types/filters'
import { defaultSearchFilters } from '../types/filters'

interface SearchState {
  query: string
  filters: SearchFilters
  results: NormalizedItem[]
  /** Whole items, not ids: the selection outlives the page of results it comes from. */
  selectedForComparison: NormalizedItem[]
  page: number
  pageSize: number
  hasNextPage: boolean
  totalEstimated: number
  partialFailures: PartialFailure[]
  sourcesUsed: string[]
  setQuery: (query: string) => void
  setFilters: (filters: SearchFilters) => void
  setResults: (items: NormalizedItem[]) => void
  setPage: (page: number) => void
  setPageMeta: (meta: {
    page: number
    hasNextPage: boolean
    totalEstimated: number
    partialFailures: PartialFailure[]
    sourcesUsed: string[]
  }) => void
  toggleCompareSelection: (item: NormalizedItem) => void
  clearCompareSelection: () => void
}

export const useSearchStore = create<SearchState>((set) => ({
  query: '',
  filters: defaultSearchFilters,
  results: [],
  selectedForComparison: [],
  page: 1,
  pageSize: 24,
  hasNextPage: false,
  totalEstimated: 0,
  partialFailures: [],
  sourcesUsed: [],
  setQuery: (query) => set({ query }),
  setFilters: (filters) => set({ filters, page: 1 }),
  setResults: (results) => set({ results }),
  setPage: (page) => set({ page }),
  setPageMeta: ({ page, hasNextPage, totalEstimated, partialFailures, sourcesUsed }) =>
    set({ page, hasNextPage, totalEstimated, partialFailures, sourcesUsed }),
  toggleCompareSelection: (item) =>
    set((state) => {
      const others = state.selectedForComparison.filter(({ id }) => id !== item.id)
      const isSelected = others.length < state.selectedForComparison.length
      return { selectedForComparison: isSelected ? others : [...others, item] }
    }),
  clearCompareSelection: () => set({ selectedForComparison: [] }),
}))
