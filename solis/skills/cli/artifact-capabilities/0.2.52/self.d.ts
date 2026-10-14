/**
 * `self` is the FORMER NAME of the `artifact` capability — renamed at
 * 0.2.0; this roster entry remains so the name published pages and
 * shipped clients know keeps resolving. Both spellings resolve
 * permanently: `solis.use("self")` and `solis.use("artifact")`
 * answer the same capability on every page that serves it (older pages
 * may also carry a `window.solis.self` member; this contract promises
 * none). New pages declare `capabilities: {artifact: {}}` and call
 * `solis.use("artifact")`; see artifact's type definitions for the
 * full surface.
 */

interface SolisCapabilityMap {
  self: typeof Solis.artifact;
}
