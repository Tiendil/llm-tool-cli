
### Migration

- Replace `journal(message=...)` with `journal(content=...)`. Positional calls still work.
- Rename the `message` parameter to `content` in custom emitters and journal factories. Factories receive `content` and `actor_id` by keyword.
- Use `content` when constructing or reading `JournalCell` and `JournalRecord`, including in subclasses and custom processors. Update dictionary lookups from `record["message"]` to `record["content"]`. Rename any custom field or attribute that already uses `content` for other data.
- Replace `$message` with `$content` in `journal.cmd`. For example, use `journal.cmd = ["log-event", "$content"]`. An unresolved `$message` stops forwarding on the first event and produces a warning.
- In automation output, identify journal records by `type == "journal"` and read `content` instead of `message`. Rename any custom journal fields named `id` or `type` to keep them visible.
- Remove imports of `JournalAutomationOutputCell` and let journal subclasses inherit `JournalCell.render_automation()`.
  If you need a custom renderer, import `AutomationOutputCell` from `llm_tool_cli.protocol.output_cells` and pass the text and metadata to `build()`.

  ```python
  AutomationOutputCell.build(
      kind="journal",
      type="journal",
      media_type="text/plain",
      content=self.content,
      timestamp=self.timestamp.isoformat(),
      actor_id=self.actor_id,
  )
  ```

### Changes

- Journal automation records now include a generated `id` and `type = "journal"`. Human and LLM journal lines still omit the generated ID.
- Journal text now uses `content` throughout the Python API, external forwarding and automation output. Ordinary warnings and native error records still use `message`.
