# dsh-shijie-ledger

`@shijie/dsh-shijie-ledger` is a plaintext, one-event-per-line Cordis session
persistence backend. It implements the public `PersistenceBackend` seam and
delegates buffering, live-session listeners, adoption, and repair sequencing to
one `PersistenceCoordinator`.

## Physical JSONL format

The first line is the normal `type: "session"` header plus storage-only
`ledger` metadata:

```json
{
  "type": "session",
  "version": 0,
  "id": "...",
  "createdAt": 0,
  "delegationDepth": 0,
  "ledger": {
    "v": 1,
    "alg": "sha256",
    "header_hash": "...",
    "genesis_hash": "..."
  }
}
```

Each later physical line contains the untouched logical event in `e` and the
three per-entry hashes in `h`:

```json
{
  "e": { "type": "turn/start", "seq": 0, "time": 0, "data": {} },
  "h": {
    "v": 1,
    "alg": "sha256",
    "event_hash": "...",
    "prev_hash": "...",
    "entry_hash": "..."
  }
}
```

The physical row also repeats the event envelope at the top level as a
read-only compatibility projection for the existing independent DoD 8/9
reader. The projection must be RFC 8785-equal to `e`. Only `e` is returned to
dsh as a `SessionEvent`; neither `h` nor the compatibility projection is added
to that logical envelope.

All physical records have one RFC 8785 encoding, but hashes are defined over
the logical values, not file bytes:

- `header_hash = SHA256(JCS(SessionHeader))`
- `genesis_hash = SHA256(JCS({alg, v, kind, header_hash}))`
- `event_hash = SHA256(JCS(e))`
- `prev_hash = genesis_hash` for seq 0, otherwise the previous `entry_hash`
- `entry_hash = SHA256(JCS({alg, v, kind, header_hash, genesis_hash,
  prev_hash, event_hash, seq}))`

This binds the chain to the algorithm version, genesis material, and complete
session header. Chunk packing and compression are fixed to `false` and
`"none"` respectively.

The result is an internal consistency check. A party able to replace the whole
file can also recompute every hash unless a chain head is signed or published
through an independent channel.

## Durability and repair

Initial materialization writes and fsyncs a temporary header-plus-first-batch
file, publishes it without overwriting an existing session, and fsyncs the
directory. Later batches are appended and the file is fsynced before
`appendBatch` resolves. Consequently a `session.append()` notification may
still be buffered by dsh, while an awaited persistence flush resolves only
after every accepted batch is durable.

On a torn final record, loading verifies the complete prefix, hashes the exact
discarded bytes, and truncates to the last verified byte offset. A complete
final record missing only its newline is recovered and rewritten. The chain
then continues from the last verified `entry_hash` through recovered events, a
normal `shijie/ledger-repair` event, and any synthetic closing events. The
repair event records the truncation offset, discarded byte count, discarded
byte SHA-256, recovery count, and reason. No auxiliary hash file is used.
