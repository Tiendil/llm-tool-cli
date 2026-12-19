
### Changes

- Added `validate_model()` to return Pydantic validation failures as an ordered list of diagnostics. Validators can raise `FieldValidationError` to preserve a diagnostic and add the field path to its scope.
