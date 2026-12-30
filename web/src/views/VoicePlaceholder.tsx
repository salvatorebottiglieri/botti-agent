export function VoicePlaceholder() {
  return (
    <section className="empty-state" aria-labelledby="voice-title">
      <div className="mascot-ring" aria-hidden="true">
        C
      </div>
      <h1 id="voice-title">Voice calls are coming</h1>
      <p>
        Reserved for the full-duplex voice workstream. This route is a
        coming-soon placeholder; nothing here captures audio or calls the
        network.
      </p>
    </section>
  );
}
