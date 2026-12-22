import { useEffect } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { MiradorWorkspace } from '../lib/mirador/MiradorWorkspace'
import { useReaderStore } from '../store/readerStore'
import { useSearchStore } from '../store/searchStore'

/** Same bound as the API that builds these links. */
const MAX_LINKED_MANIFESTS = 16

/** Manifests named by a shared link: /reader?manifest=…&manifest=… */
function linkedManifestUrls(params: URLSearchParams): string[] {
  const urls = params.getAll('manifest').filter((url) => /^https?:\/\//i.test(url))
  return Array.from(new Set(urls)).slice(0, MAX_LINKED_MANIFESTS)
}

export function ReaderPage() {
  const [searchParams] = useSearchParams()
  const openManifestUrls = useReaderStore((state) => state.openManifestUrls)
  const viewMode = useReaderStore((state) => state.readerConfig.viewMode)
  const showMetadata = useReaderStore((state) => state.readerConfig.showMetadata)
  const setViewMode = useReaderStore((state) => state.setViewMode)
  const setShowMetadata = useReaderStore((state) => state.setShowMetadata)

  const selectedForComparison = useSearchStore((state) => state.selectedForComparison)
  const setOpenManifestUrls = useReaderStore((state) => state.setOpenManifestUrls)

  useEffect(() => {
    const urls = linkedManifestUrls(searchParams)
    if (urls.length > 0) {
      setOpenManifestUrls(urls)
      setViewMode('single')
    }
  }, [searchParams, setOpenManifestUrls, setViewMode])

  const selectedManifestUrls = selectedForComparison.flatMap((item) =>
    item.manifest_url ? [item.manifest_url] : [],
  )

  const manifestUrls = viewMode === 'compare' ? selectedManifestUrls : openManifestUrls

  return (
    <section className="space-y-4" aria-label="Espace de lecture">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-lg font-semibold">Lecture</h1>
        <Link className="rounded border border-slate-300 px-3 py-1 text-sm" to="/search">
          Retour vers Recherche
        </Link>
      </div>

      <p className="text-sm text-slate-600">Mirador est utilisé ici uniquement comme workspace de lecture.</p>

      <div className="flex flex-wrap items-center gap-3 rounded-md border border-slate-200 bg-white p-3 text-sm">
        <fieldset className="flex flex-wrap items-center gap-3">
          <legend className="sr-only">Mode de vue</legend>
          <label className="flex items-center gap-2">
            <input
              checked={viewMode === 'single'}
              type="radio"
              name="viewMode"
              value="single"
              onChange={() => setViewMode('single')}
            />
            Lecture en cours ({openManifestUrls.length})
          </label>
          <label className="flex items-center gap-2">
            <input
              checked={viewMode === 'compare'}
              type="radio"
              name="viewMode"
              value="compare"
              onChange={() => setViewMode('compare')}
            />
            Comparaison ({selectedManifestUrls.length})
          </label>
        </fieldset>
        <label className="flex items-center gap-2">
          <input
            checked={showMetadata}
            type="checkbox"
            onChange={(event) => setShowMetadata(event.target.checked)}
          />
          Afficher les métadonnées
        </label>
      </div>

      <MiradorWorkspace
        manifestUrls={manifestUrls}
        initialView={viewMode}
        showMetadata={showMetadata}
      />
    </section>
  )
}
