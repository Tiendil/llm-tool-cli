
### Migration

- Replace `output.get().journal(message).unwrap()` with `output.get().journal(message)`. The method now returns `None`. Update custom emitters to match.
- Keep handling the result of `emit()` for merge failures.
- If forwarding is mandatory, ensure `journal.cmd` is set and handle the result of `config.journal.processor().process(record)` directly. Omit `journal_processor` when constructing the emitter to avoid sending records twice.

### Changes

- When a journal processor reports a failure, the stream emitter stops forwarding and reports one warning. Console progress continues and the main command keeps its exit status.
- Malformed journal commands still fail configuration loading. A field missing from a particular record now triggers the forwarding warning.
