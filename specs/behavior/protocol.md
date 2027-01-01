# Shared output protocol support

## Goal of the document

This document describes the shared output protocol contract.

## Scope

Reusable output mechanics; consumer-specific records/journal layouts, command parsing/execution, and exit selection are out of scope.

## Output protocols

Stable protocols MUST be `human`, `llm`, and `automation`.
Logical-cell projections MUST support every protocol and MAY produce different representations for each protocol.

## Output cells

Output cells MUST represent prepared output data, carrying:

- UUID id, defaulting to a new UUID4.
- consumer-defined kind.
- optional media type.
- optional text.
- string-keyed metadata, defaulting empty.

Kinds/media types MUST remain consumer-extensible.
Compact ids MUST be URL-safe Base64 UUID bytes without padding.

Construction MUST support general, metadata-only, and Markdown cells, collecting named metadata.
Metadata-only cells MUST omit content/media type; Markdown MUST use `text/markdown`.
Content without media type, including empty text, MUST raise internally.
Construction MUST NOT render/write.

Metadata conversion MUST preserve:

- strings.
- integers.
- booleans.
- nulls.
- string lists, including empty lists.

It MUST stringify everything else without stripping strings or recursively converting collections.

**Example:** String lists remain lists; mixed lists/floats become strings.

## Logic cells

Logic cells MUST hold projection data and render an ordered list of zero or more selected-protocol output cells through explicit projections.
Consumers MUST be able to define application payloads and their order.
Consumers MAY share equivalent projections.
Rendering MUST leave data unchanged and MUST NOT load files, execute commands, or output.
Automatically generated output-cell ids MUST be fresh on repeated rendering.
Output submission MUST accept logic cells.

Content-cell rendering MUST support one identical payload in every protocol, with:

- kind.
- media type.
- content.
- metadata.

Content cells MUST support metadata-only payloads and reject all content without media type, including empty content.

**Example:** Domain data can project to grouped Markdown for text and separate metadata records for automation.

## Cell formatting

Cells MUST render immutable UTF-8 bytes with terminators, without:

- reselection.
- stream choice.
- output.
- error classification.
- exit policy.

Formatting MUST use a zero-based position, positive total, and the canonical tool name under Application identity in `specs/behavior/cli.md`, with `0 <= position < total`.
Single/multiple-cell boundaries MUST be preserved.
Human and automation output MUST NOT add the tool name or a framing label.

### Human cells

Human output MUST use plain text blocks without cell borders, generated ids, or media-type declarations.
Generic blocks MUST show sorted metadata as `key: value`, followed by a blank line and stripped nonempty content when present.
Metadata values MUST retain their string representations, including `True`, `False`, and `None`.
The `type` field MUST be omitted only when its value equals the cell kind; other application metadata, including an application-supplied `id`, MUST remain visible.
Absent or empty content MUST omit the content section.
When neither visible metadata nor content remains, the block MUST show the cell kind.
Blocks MUST end with two newlines, preserving separation between consecutive results.

Human environment errors MUST show the message and guidance first, prefixed with `Error:`, followed by diagnostic metadata in a separate block when present.
Human warnings MUST show `Warning:` followed by the warning message, without record-field labels.
These diagnostic prefixes MUST remain visible for empty messages without trailing spaces.
Compact journal output MUST follow the journal formatting contract below.

### LLM cells

Text MUST emit kind, optional media type, then sorted metadata as strings, including `True`, `False`, and `None`.
Nonempty content MUST follow a blank line with surrounding whitespace stripped; absent/empty content MUST omit that section.
Cells MUST open with `--<label>-CELL <id> BEGIN--`, use `key=value` fields, and end with `--<label>-CELL <id> END--` and one newline.
The label MUST be the tool name with its ASCII letters uppercased, without changing the name used for storage.
Ids MUST use compact form.

**Example:** The name `demo-tool` produces `--DEMO-TOOL-CELL <id> BEGIN--`.

### Automation cells

Automation MUST use shared JSON Lines with top-level metadata, `id`, and `content`.
Id MUST default to compact form but metadata `id` MUST override it.
Structured record fields MAY add top-level JSON values and MUST take precedence over the generated `id` and same-named metadata.
Actual content MUST override any supplied `content` field.
Absent content MUST be represented as null.
Kind, media type, and label MUST NOT be added automatically.
These priorities preserve the flattened record contract.

Each shared journal cell MUST produce one automation record with the following fields.

- `id` — a fresh compact cell ID.
- `type` — `journal`.
- `content` — the original text, including whitespace and line breaks.
- `timestamp` — the event time in ISO 8601 format.
- `actor_id` — the actor or null.

Additional journal fields MUST appear as top-level metadata and MUST NOT replace the generated `id` or the journal `type`.

## Environment-error cells

Error logic cells MUST preserve the supplied diagnostic data for rendering, including typed context and guidance.
Projection MUST produce one ordinary Markdown `error` cell per protocol with identical payloads.
Formatted message MUST become content without a prefix or duplicate `message` metadata.
A nonempty scope MUST appear after the formatted message as a `Scope: ` line of literal labels joined by ` > ` in entry order, without duplicate metadata.
It MUST NOT have a preceding newline when the formatted message is empty.
Guidance MUST be formatted/trimmed:

- one fix: new line prefixed `Way to fix: `.
- multiple fixes, in order:

  - a blank line.
  - `Ways to fix:`.
  - a blank line.
  - `- ` bullets.

- no fixes: no added text.

Remaining native diagnostic fields MUST become converted metadata, including:

- `type = error`.
- code.
- context.
- optional nulls.

Errors MUST remain unchanged; private causes/templates MUST be excluded.
Presentation and serialization MUST follow the selected protocol's cell formatting, including the specialized human diagnostic presentation.
Error-cell rendering MUST NOT select streams or terminate the process.
Journal conversion MUST preserve a nonempty scope as an ordered list in the record's attributes, separate from `content`.

## JSON Lines serialization

Serialization MUST return one supplied string-keyed mapping as one JSON object plus newline, without envelopes/extra fields.
Serialization MUST:

- sort keys.
- preserve Unicode.
- escape newlines.
- use compact separators.
- support nested values/empty records.
- reject non-finite numbers.

Unsupported values MUST propagate encoder exceptions.

## Output delivery

Output MUST have an independent, programmatically replaceable scope usable without projects.
Ordinary cells MUST remain pending until explicit flush or successful completion.
Warnings MUST follow results in insertion order without deduplication.
Supported journal/warning defaults MUST be independently overridable.
Disabling flags MUST reroute rather than suppress cells.
Flags MUST NOT serialize.

The stream emitter MUST keep warnings, journals and cells without an aggregation key separate.
Two ordinary cells match when they have the same concrete type and both supply the same key.
When a match arrives, the emitter MUST apply the pending cell's merge rule immediately.
The result MUST keep the first cell's position in every protocol.
A flush or discard MUST start a new batch.

For example, a search tool finds two matches in `a.py`, one in `b.py`, then three more in `a.py`.
If it groups counts by file, it reports five for `a.py` followed by one for `b.py`.

A merge MUST leave both inputs unchanged.
Attempting a merge without a rule or changing the cell's type, key or delivery flags MUST raise an internal error.
If a merge reports an expected failure, the emitter MUST stop that submission, keep earlier results and return the errors unchanged.

Cells MAY prohibit journaling; generic content cells MUST do so.
Enabling prohibited delivery MUST fail construction; unsupported conversion MUST raise internally, never derive messages from rendered content.

Before any processor failure, journal-marked submissions MUST synchronously convert to fresh records and process before console delivery/buffering.
Conversion MUST use cell data only, without context reads, I/O, or output projection.
Journal content MUST summarize events or results with useful IDs or counts independently of stdout.
It MUST NOT copy document bodies, action instructions or listings.
Attributes MUST add useful context beyond stdout.
Explicit journal and diagnostic messages MAY serve as the content directly.

Records for external processors MUST contain the following fields.

- `content` with the journal text.
- `timestamp` with the event time.
- `actor_id` with the actor or null.
- optional structured attributes.

Console rendering MUST NOT add its generated cell ID or journal type to the forwarded record.
Dictionary output MUST flatten attributes/common fields, giving common fields precedence and excluding flags.
Existing journal timestamps MUST be preserved; other records MUST receive submission-time timestamps, not flush-time timestamps.
Explicit message journaling MUST use the configured factory, defaulting to a shared journal cell; directly submitted cells MUST bypass it.
Omitted actors MUST become `agent` for LLM and protocol name otherwise; explicit null or other values MUST win.

Successful processing MUST immediately output journals, except journal+warning cells MUST wait with final warnings.
Default no-op processing MUST succeed without effects and MUST NOT suppress console output.

Explicit message journaling MUST return no value.
For both explicit messages and directly submitted journal cells, a failed processor result MUST NOT fail submission or interrupt console delivery.
The stream emitter MUST queue one warning that forwarding has stopped, even when the processor returns an empty error list.
If the processor reports errors, the warning MUST include the first error's message on the same line.
The emitter MUST deliver the affected cell and the rest of the submission normally.
It MUST skip further journal conversion and processing for its lifetime.
Flush/discard MUST NOT reset failure; other emitters MUST have independent state.
Flush MUST NOT repeat processing.

Ordering MUST hold within immediate journals, ordinary buffers, and warnings; journals MAY overtake earlier buffered results.
Flush MUST render the complete final batch before writing, clear consumed buffers, and flush the stream.
Every cell in a batch MUST use the same protocol and tool name selected at the start of rendering.
Output MUST preserve submission order after aggregation and each projection's cell order.
Cell positions and totals MUST describe the complete flattened sequence.
Batch text MUST preserve each cell's UTF-8 output without added separators.

A single output MUST have position zero/total one; empty batches/projections MUST produce no text.
Framing, Unicode, and terminators MUST survive unchanged.
Rendering/decoding failures MUST precede any write.
Stream failures MUST propagate; failed writes MUST NOT be replayed automatically.

All cells from an emitter MUST use one text stream selected when the emitter is created, defaulting to current stdout at each delivery without requiring a binary buffer.
Submissions MUST NOT select streams.
Writing MUST NOT add newlines, alter stream encoding, or close the stream.
Immediate journals MUST flush that same stream.

**Example:** A journal submitted between two results is output immediately.
A subsequent warning waits until flush, which outputs both results followed by the warning.

Human and LLM journal lines MUST omit the generated cell ID.
Compact journals MUST escape backslashes, carriage returns, and line feeds into one physical line without truncation.
Automation MUST preserve journal strings with JSON escaping.
Journal flags MUST NOT replace a cell's own presentation with compact formatting.

External command processors MUST run argument lists directly without shells and capture output.
Journal commands MUST receive empty standard input without consuming the caller's input.

Each argument starting with `$` MUST name one record field, such as `$content`.
The name after `$` is case-sensitive and MUST match `[A-Za-z_][A-Za-z0-9_]*`.
The processor MUST replace each reference once and pass other arguments unchanged.
It MUST convert nulls to empty arguments, dates and times to ISO strings, and other values to strings.
Destination processors MAY format those values without mutating records.

When loading journal configuration, the library MUST reject an empty command or executable, arguments containing NUL and malformed field references.
Field availability and substituted values depend on the record and MUST be checked when forwarding it.
The processor MUST report the following configuration errors before execution.

- An empty command or executable.
- An argument containing NUL.
- A malformed reference or a missing field.

OS execution failures/nonzero exits MUST return a distinct command-execution diagnostic with command, available return code, and diagnostic details.
Successful subprocess stdout MUST NOT be copied to console.

**Example:** A valid command refers to `$task_id`, but a progress record has no such field.
The processor reports the missing field without running the command.
The emitter displays the progress message, stops forwarding and delivers one warning after the command's results or errors.
