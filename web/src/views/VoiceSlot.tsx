const VOICE_LABEL = "Voice call — coming with the voice workstream";

export function VoiceSlot() {
  return (
    <button
      type="button"
      className="btn voice-slot"
      disabled
      aria-label={VOICE_LABEL}
      title={VOICE_LABEL}
    >
      Call
    </button>
  );
}
