/// The three answers a consent request offers, and the rule that the label the
/// card shows is the message that gets sent.
///
/// Mirrors `CONSENT_OPTIONS` in `src/cortex/shared/access.py`, in the same
/// order. `parse_consent_reply` parses the chat answer case-insensitively, but
/// the app sends the label verbatim: the UI cannot drift from the parser while
/// `test/consent_options_test.dart` compares this list with the Python tuple on
/// every `flutter test`.
library;

/// The consent answers, in UI order.
const List<String> consentOptions = <String>[
  'approve',
  'approve for this session',
  'deny',
];
