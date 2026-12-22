import { useEffect, useMemo, useRef, useState } from 'react'

import { MIRADOR_CONTAINER_ID, buildMiradorConfig } from './miradorConfig'

export interface MiradorWorkspaceProps {
  manifestUrls: string[]
  initialView?: 'single' | 'compare'
  showMetadata?: boolean
  onStateChange?: (state: unknown) => void
}

interface MiradorModule {
  viewer: (config: unknown) => {
    unmount?: () => void
    store?: {
      getState: () => unknown
      subscribe: (listener: () => void) => () => void
    }
  }
}

/**
 * Mirador-based reading workspace.
 * It receives already-resolved manifest URLs and does not perform discovery logic.
 */
export function MiradorWorkspace({
  manifestUrls,
  initialView = 'single',
  showMetadata = true,
  onStateChange,
}: MiradorWorkspaceProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const onStateChangeRef = useRef(onStateChange)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [isLoading, setIsLoading] = useState(false)

  // Keep callback ref in sync without triggering effect re-runs
  onStateChangeRef.current = onStateChange

  const stableUrls = useMemo(
    () => Array.from(new Set(manifestUrls.filter((u) => u.length > 0))),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [JSON.stringify(manifestUrls)],
  )

  useEffect(() => {
    const container = containerRef.current
    if (!container || stableUrls.length === 0) {
      return
    }

    let isMounted = true
    let unsubscribe: (() => void) | undefined
    let unmount: (() => void) | undefined
    setIsLoading(true)

    async function mountMirador() {
      try {
        const module = (await import('mirador')) as unknown as { default?: MiradorModule } & MiradorModule
        const mirador = module.default ?? module

        if (!isMounted || !container) {
          return
        }

        const config = buildMiradorConfig({
          manifestUrls: stableUrls,
          initialView,
          showMetadata,
        })

        const instance = mirador.viewer(config)
        unmount = () => instance.unmount?.()

        if (instance.store) {
          unsubscribe = instance.store.subscribe(() => {
            onStateChangeRef.current?.(instance.store?.getState())
          })
        }

        setLoadError(null)
      } catch (error) {
        if (isMounted) {
          setLoadError(error instanceof Error ? error.message : 'Unable to initialize Mirador')
        }
      } finally {
        if (isMounted) {
          setIsLoading(false)
        }
      }
    }

    mountMirador()

    return () => {
      isMounted = false
      unsubscribe?.()
      unmount?.()
    }
  }, [stableUrls, initialView, showMetadata])

  if (stableUrls.length === 0) {
    return (
      <div className="rounded-md border border-dashed border-slate-300 p-6 text-sm text-slate-600">
        Aucun manifest ouvert. Revenez à la recherche pour préparer une lecture.
      </div>
    )
  }

  return (
    <>
      {isLoading && <p className="text-sm text-slate-600">Chargement de Mirador...</p>}
      {loadError && (
        <div role="alert" className="rounded-md border border-red-300 bg-red-50 p-4 text-sm text-red-700">
          Impossible de charger Mirador : {loadError}
        </div>
      )}
      {/* Mirador is absolutely positioned: without "relative" it covers the whole page. */}
      <div
        ref={containerRef}
        id={MIRADOR_CONTAINER_ID}
        className="relative h-[75vh] min-h-[480px] overflow-hidden rounded-md border border-slate-200 bg-white"
      />
    </>
  )
}
