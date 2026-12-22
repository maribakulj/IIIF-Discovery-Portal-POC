declare module 'mirador' {
  const mirador: {
    viewer: (config: unknown) => {
      unmount?: () => void
      store?: {
        getState: () => unknown
        subscribe: (listener: () => void) => () => void
      }
    }
  }

  export default mirador
}
