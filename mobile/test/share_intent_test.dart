/// The share gate and the real `cortex/share` channel contract.
library;

import 'package:cortex_mobile/src/platform/share_intent.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

/// A real URL with a query and a fragment: the share must keep every byte.
const String _sharedUrl = 'https://example.com/notes/on-memory?ref=share#top';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('sharedTextOf accepts text/plain and returns the text verbatim', () {
    expect(
      sharedTextOf(<Object?, Object?>{'mimeType': 'text/plain', 'text': 'hello'}),
      'hello',
    );
    expect(
      sharedTextOf(<Object?, Object?>{
        'mimeType': 'text/plain; charset=utf-8',
        'text': _sharedUrl,
        // Browsers put the page title here; it must never be joined in.
        'subject': 'On memory',
      }),
      _sharedUrl,
    );
    // The text is returned exactly as it arrived: surrounding whitespace stays.
    expect(
      sharedTextOf(<Object?, Object?>{'mimeType': 'text/plain', 'text': '  $_sharedUrl\n'}),
      '  $_sharedUrl\n',
    );
  });

  test('sharedTextOf rejects other mime types and blank text', () {
    expect(
      sharedTextOf(<Object?, Object?>{'mimeType': 'text/html', 'text': '<p>hello</p>'}),
      isNull,
    );
    expect(
      sharedTextOf(<Object?, Object?>{'mimeType': 'image/png', 'text': _sharedUrl}),
      isNull,
    );
    expect(
      sharedTextOf(<Object?, Object?>{'text': _sharedUrl}),
      isNull,
    );
    expect(
      sharedTextOf(<Object?, Object?>{'mimeType': 'text/plain'}),
      isNull,
    );
    expect(
      sharedTextOf(<Object?, Object?>{'mimeType': 'text/plain', 'text': 42}),
      isNull,
    );
    expect(
      sharedTextOf(<Object?, Object?>{'mimeType': 'text/plain', 'text': '   '}),
      isNull,
    );
    expect(sharedTextOf(null), isNull);
  });

  test('the cortex/share channel answers with the payload the activity holds', () async {
    expect(SystemSharePlatform.channel.name, 'cortex/share');
    String? method;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(SystemSharePlatform.channel, (call) async {
      method = call.method;
      return <Object?, Object?>{
        'mimeType': 'text/plain',
        'text': _sharedUrl,
      };
    });
    addTearDown(() {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(SystemSharePlatform.channel, null);
    });

    final payload = await const SystemSharePlatform().takeSharedContent();

    expect(method, 'takeSharedContent');
    expect(payload, isNotNull);
    expect(payload!.keys.toSet(), <Object?>{'mimeType', 'text'});
    expect(payload['mimeType'], 'text/plain');
    expect(payload['text'], _sharedUrl);
  });

  test('a missing or failing channel answers no share', () async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(SystemSharePlatform.channel, null);
    expect(await const SystemSharePlatform().takeSharedContent(), isNull);

    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(SystemSharePlatform.channel, (call) async {
      throw PlatformException(code: 'boom');
    });
    addTearDown(() {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(SystemSharePlatform.channel, null);
    });
    expect(await const SystemSharePlatform().takeSharedContent(), isNull);
  });
}
