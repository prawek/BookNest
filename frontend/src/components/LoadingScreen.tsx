export default function LoadingScreen() {
  return (
    <div className="app-loading reader-loading" role="status" aria-live="polite">
      <span className="loading-spinner" aria-hidden="true" />
      <span>Загружаю книгу…</span>
    </div>
  )
}
