/**
 * `solis.use(name)` — the one way to reach a capability.
 *
 *   const db = await solis.use("db");
 *   if (!db) return renderWithoutDb(); // design for absence
 *   db.collection("tasks").onSnapshot(render);
 *
 * Resolves the capability's namespace once this view can run the
 * capability's code, or `null` when it cannot: the capability is not
 * served on this view, was not granted at initialization, or its module
 * failed to load. The null cases are indistinguishable by design —
 * design for absence, exactly as `permissions.state()` documents. (Chat
 * artifacts use a different, flat `window.solis`; neither `use()` nor
 * these namespaces exist there.)
 *
 * Timing. Inside a viewer the page is framed and `window.solis` exists
 * before any of your script runs. Served top-level by the platform, as
 * its own page on the artifact's own host, it has the same `use`-only
 * `window.solis` before your script too, and every `use()` resolves
 * `null` there for now; any other top-level copy of the page (a saved
 * file, another host) has no `window.solis` at all. This contract
 * promises nothing on it but `use`: treat `window.solis.db`,
 * `window.solis.room` and every other capability member as `undefined`
 * at every moment. The namespace arrives later, through the promise, once
 * the viewer has answered and the module has loaded — never during your
 * script's first synchronous run, and not ordered against
 * `DOMContentLoaded` either way, so don't assume the DOM is complete
 * when it resolves. Render the page without it and light features up
 * when it resolves. Framed by a host that never answers, it resolves
 * `null` after 10 s.
 *
 * The resolved namespace is platform-owned and read-only: a frozen
 * object whose members are the capability's functions. Call them and
 * keep the reference; assigning to it, `Object.defineProperty` on it,
 * or replacing a member throws (or silently does nothing). For helpers
 * of your own, wrap it in your own object.
 *
 * `use()` answers one question: can this view run the capability's
 * code? Permission stays on the calls themselves — a consent prompt,
 * rate limit, or policy refusal arrives on the first call, never here.
 * For a capability this view serves the promise is memoized — every
 * `use("db")` yields the same promise object; a name not served
 * resolves `null` (with no stable promise identity).
 */
interface SolisCapabilityMap {}

interface Solis {
  /**
   * See {@link SolisCapabilityMap} for the names `use()` accepts on
   * this contract version; an unknown name is a compile error in typed
   * authoring and resolves `null` at runtime.
   */
  use<K extends keyof SolisCapabilityMap & string>(
    name: K,
  ): Promise<SolisCapabilityMap[K] | null>;
}

// Capability authors: register your namespace type on
// `interface SolisCapabilityMap` in your own contract.d.ts — one line,
// same declaration-merging pattern as `interface Solis`.
interface Window {
  solis: Solis;
}
