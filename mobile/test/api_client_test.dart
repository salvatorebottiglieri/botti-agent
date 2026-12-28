/// The HTTP client: request shape, per-route parsing and the streaming turn.
library;

import 'dart:async';
import 'dart:convert';

import 'package:cortex_mobile/src/api/cortex_api.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/api/turn_event.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

HttpCortexApi apiWith(MockClient client, {String baseUrl = 'http://10.0.2.2:8000'}) {
  return HttpCortexApi(baseUrl: baseUrl, token: 'ctx_test', client: client);
}

void main() {
  test('health keeps the per-component status and latency', () async {
    final api = apiWith(
      MockClient((request) async {
        expect(request.method, 'GET');
        expect(request.url.toString(), 'http://10.0.2.2:8000/health');
        return http.Response(
          jsonEncode(<String, Object?>{
            'status': 'healthy',
            'version': '0.1.0',
            'timestamp': '2026-01-01T00:00:00Z',
            'components': <String, Object?>{
              'database': <String, Object?>{'status': 'healthy', 'latency_ms': 2.5},
              'mqtt': <String, Object?>{'status': 'unknown'},
            },
          }),
          200,
        );
      }),
    );

    final health = await api.health();
    expect(health.isHealthy, isTrue);
    expect(health.components['database']!.latencyMs, 2.5);
    expect(health.components['mqtt']!.status, 'unknown');
    expect(health.roundTrip, isNotNull);
  });

  test('every request carries the bearer token, and the base path is kept', () async {
    final seen = <String>[];
    final api = apiWith(
      MockClient((request) async {
        seen.add('${request.method} ${request.url} ${request.headers['authorization']}');
        return http.Response('[]', 200);
      }),
      baseUrl: 'https://cortex.example.test/cortex/',
    );

    await api.listSessions();
    expect(
      seen.single,
      'GET https://cortex.example.test/cortex/sessions?limit=20 Bearer ctx_test',
    );
  });

  test('sessions parse, and end/resume hit the right routes', () async {
    final calls = <String>[];
    final api = apiWith(
      MockClient((request) async {
        calls.add('${request.method} ${request.url.path}');
        final body = jsonEncode(<String, Object?>{
          'id': 'abc',
          'state': 'active',
          'created_at': '2026-01-01T10:00:00Z',
          'last_activity_at': '2026-01-01T10:05:00Z',
          'metadata': <String, Object?>{},
          'trace_enabled': false,
        });
        return http.Response(
          request.url.path.endsWith('/sessions') ? '[$body]' : body,
          200,
        );
      }),
    );

    final sessions = await api.listSessions();
    expect(sessions.single.id, 'abc');
    expect(sessions.single.activity, DateTime.parse('2026-01-01T10:05:00Z'));

    await api.endSession('abc');
    await api.resumeSession('abc');
    expect(calls, <String>[
      'GET /sessions',
      'POST /sessions/abc/end',
      'POST /sessions/abc/resume',
    ]);
  });

  test('a goal detail answers either shape and both become a Goal', () async {
    final api = apiWith(
      MockClient((request) async {
        if (request.url.path.endsWith('/goals/running')) {
          return http.Response(
            jsonEncode(<String, Object?>{
              'id': 'running',
              'description': 'Tidy the notes',
              'status': 'running',
              'priority': 'high',
              'created_at': 1767261600.0,
              'steps': <Object?>[
                <String, Object?>{'step_number': 1, 'action': 'grep', 'result': '3 hits'},
              ],
            }),
            200,
          );
        }
        return http.Response(
          jsonEncode(<String, Object?>{
            'goal_id': 'done',
            'success': true,
            'message': 'All tidy',
            'iterations': 4,
            'error': null,
          }),
          200,
        );
      }),
    );

    final running = await api.getGoal('running');
    expect(running.status, 'running');
    expect(running.steps.single.action, 'grep');
    expect(running.createdAt!.isUtc, isTrue);

    final done = await api.getGoal('done');
    expect(done.status, 'completed');
    expect(done.succeeded, isTrue);
    expect(done.iterations, 4);
  });

  test('a non-200 answer becomes a CortexApiException with the server detail', () async {
    final api = apiWith(
      MockClient((request) async {
        return http.Response(
          jsonEncode(<String, Object?>{
            'detail': <String, Object?>{'error': 'not_found', 'detail': 'Session not found'},
          }),
          404,
        );
      }),
    );

    await expectLater(
      api.getSession('missing'),
      throwsA(
        isA<CortexApiException>()
            .having((e) => e.statusCode, 'statusCode', 404)
            .having((e) => e.code, 'code', 'not_found')
            .having((e) => e.message, 'message', 'Session not found'),
      ),
    );
  });

  test('the turn stream decodes frames arriving in arbitrary chunks', () async {
    final chunks = <String>[
      'id: 1\nevent: turn\ndata: {"turn_id":"turn-1","session_id":"abc"}\n\n',
      'id: 2\nevent: thinking\ndata: {"message":"on it"}\n\n',
      'id: 3\nevent: tool_start\ndata: {"tool_name":"file_read",',
      '"tool_call_id":"c1"}\n\nid: 4\nevent: tool_done\ndata: {"tool_name":"file_read",',
      '"tool_call_id":"c1","success":true,"execution_time_ms":8}\n\n',
      'id: 5\nevent: text\ndata: {"delta":"Hel',
      'lo"}\n\nid: 6\nevent: done\ndata: {"final_message":"Hello","tool_calls":[],"iterations":1}\n\n',
    ];
    final api = apiWith(
      MockClient.streaming((request, body) async {
        expect(request.method, 'POST');
        expect(request.url.path, '/chat/stream');
        expect(request.headers['accept'], contains('text/event-stream'));
        final sent = jsonDecode(await body.bytesToString());
        expect(sent, <String, Object?>{'message': 'hi', 'session_id': 'abc'});
        return http.StreamedResponse(
          Stream<List<int>>.fromIterable(chunks.map(utf8.encode)),
          200,
        );
      }),
    );

    final frames = await api.streamChat(sessionId: 'abc', message: 'hi').toList();
    expect(frames.map((f) => f.event.runtimeType), <Type>[
      TurnOpenedEvent,
      ThinkingEvent,
      ToolStartEvent,
      ToolDoneEvent,
      TextDeltaEvent,
      TurnDoneEvent,
    ]);
    expect(frames.map((f) => f.seq), <int?>[1, 2, 3, 4, 5, 6]);
    final opened = frames.first.event as TurnOpenedEvent;
    expect(opened.turnId, 'turn-1');
    expect(opened.sessionId, 'abc');
    expect((frames[4].event as TextDeltaEvent).delta, 'Hello');
    expect((frames.last.event as TurnDoneEvent).iterations, 1);
  });

  test('resumeTurn hits /chat/stream/resume with the cursor and bearer auth', () async {
    final api = apiWith(
      MockClient.streaming((request, body) async {
        expect(request.method, 'GET');
        expect(request.url.path, '/chat/stream/resume');
        expect(
          request.url.queryParameters,
          <String, String>{'session_id': 'abc', 'turn_id': 'turn-9', 'after': '4'},
        );
        expect(request.headers['authorization'], 'Bearer ctx_test');
        expect(request.headers['accept'], contains('text/event-stream'));
        final chunks = <String>[
          'id: 5\nevent: text\ndata: {"delta":"tail"}\n\n',
          'id: 6\nevent: done\ndata: {"final_message":"Hello","tool_calls":[],"iterations":1}\n\n',
        ];
        return http.StreamedResponse(
          Stream<List<int>>.fromIterable(chunks.map(utf8.encode)),
          200,
        );
      }),
    );

    final frames =
        await api.resumeTurn(sessionId: 'abc', turnId: 'turn-9', after: 4).toList();
    expect(frames.map((f) => f.seq), <int?>[5, 6]);
    expect((frames.first.event as TextDeltaEvent).delta, 'tail');
    expect(frames.last.event, isA<TurnDoneEvent>());
  });

  test('resumeTurn 404 no_resumable_turn carries the code before any event', () async {
    final api = apiWith(
      MockClient.streaming((request, body) async {
        return http.StreamedResponse(
          Stream<List<int>>.value(
            utf8.encode(
              jsonEncode(<String, Object?>{
                'detail': <String, Object?>{
                  'error': 'no_resumable_turn',
                  'detail': 'No resumable turn for this session',
                },
              }),
            ),
          ),
          404,
        );
      }),
    );

    await expectLater(
      api.resumeTurn(sessionId: 'abc', turnId: 'turn-9', after: 4).toList(),
      throwsA(
        isA<CortexApiException>()
            .having((e) => e.statusCode, 'statusCode', 404)
            .having((e) => e.code, 'code', 'no_resumable_turn')
            .having((e) => e.message, 'message', 'No resumable turn for this session'),
      ),
    );
  });

  test('a 404 before the stream is an exception, not an empty turn', () async {
    final api = apiWith(
      MockClient.streaming((request, body) async {
        return http.StreamedResponse(
          Stream<List<int>>.value(
            utf8.encode(
              jsonEncode(<String, Object?>{
                'detail': <String, Object?>{'error': 'not_found', 'detail': 'Session not found'},
              }),
            ),
          ),
          404,
        );
      }),
    );

    await expectLater(
      api.streamChat(sessionId: 'gone', message: 'hi').toList(),
      throwsA(isA<CortexApiException>().having((e) => e.isNotFound, 'isNotFound', isTrue)),
    );
  });

  test('the URL is normalised: https when no scheme, one slash either way', () {
    final withSlash = HttpCortexApi(baseUrl: ' cortex.example.test:8000/ ', token: 't');
    final withoutSlash = HttpCortexApi(baseUrl: 'https://cortex.example.test:8000', token: 't');
    expect(withSlash.baseUri, withoutSlash.baseUri);
    expect(withSlash.baseUri.toString(), 'https://cortex.example.test:8000');
    withSlash.close();
    withoutSlash.close();
  });

  test('an unhealthy component keeps its error text', () async {
    final api = apiWith(
      MockClient((request) async {
        return http.Response(
          jsonEncode(<String, Object?>{
            'status': 'unhealthy',
            'version': '0.2.0',
            'timestamp': '2026-01-01T00:00:00Z',
            'components': <String, Object?>{
              'database': <String, Object?>{
                'status': 'unhealthy',
                'error': 'connection refused',
              },
            },
          }),
          200,
        );
      }),
    );
    final health = await api.health();
    expect(health.components['database']!.error, 'connection refused');
    expect(health.isHealthy, isFalse);
  });

  test('a session conversation parses messages and roles', () async {
    final api = apiWith(
      MockClient((request) async {
        return http.Response(
          jsonEncode(<String, Object?>{
            'session': <String, Object?>{
              'id': 'abc',
              'state': 'idle',
              'created_at': '2026-01-01T10:00:00Z',
              'last_activity_at': '2026-01-01T10:01:00Z',
            },
            'messages': <Object?>[
              <String, Object?>{
                'id': 'm1',
                'role': 'user',
                'content': 'hello',
                'created_at': '2026-01-01T10:00:30Z',
              },
              <String, Object?>{
                'id': 'm2',
                'role': 'assistant',
                'content': 'hi there',
                'created_at': '2026-01-01T10:01:00Z',
              },
            ],
          }),
          200,
        );
      }),
    );
    final conversation = await api.getSession('abc');
    expect(conversation.session.canResume, isTrue);
    expect(conversation.messages.first.isUser, isTrue);
    expect(conversation.messages.last.content, 'hi there');
  });

  test('a transport failure is a null-status exception', () async {
    final api = apiWith(
      MockClient((request) async => throw http.ClientException('connection refused')),
    );
    await expectLater(
      api.health(),
      throwsA(isA<CortexApiException>().having((e) => e.statusCode, 'statusCode', isNull)),
    );
  });

  group('notification routes', () {
    test('registerPushSubscription POSTs the endpoint and omits a null device label', () async {
      late String method;
      late String path;
      late Map<String, dynamic> sent;
      final api = apiWith(
        MockClient((request) async {
          method = request.method;
          path = request.url.path;
          sent = jsonDecode(request.body) as Map<String, dynamic>;
          return http.Response(
            jsonEncode(<String, Object?>{
              'id': 'sub-1',
              'endpoint': 'https://ntfy.example/topic',
              'device_label': null,
              'created_at': '2026-01-01T00:00:00Z',
              'updated_at': '2026-01-01T00:00:00Z',
            }),
            200,
          );
        }),
      );

      final subscription = await api.registerPushSubscription(
        endpoint: 'https://ntfy.example/topic',
      );
      expect(method, 'POST');
      expect(path, '/notifications/subscriptions');
      expect(sent, <String, Object?>{'endpoint': 'https://ntfy.example/topic'});
      expect(subscription.id, 'sub-1');
      expect(subscription.endpoint, 'https://ntfy.example/topic');
      expect(subscription.deviceLabel, isNull);

      await api.registerPushSubscription(
        endpoint: 'https://ntfy.example/topic',
        deviceLabel: 'Pixel',
      );
      expect(sent, <String, Object?>{
        'endpoint': 'https://ntfy.example/topic',
        'device_label': 'Pixel',
      });
    });

    test('removePushSubscription accepts 204 and 404 and throws on 500', () async {
      final calls = <String>[];
      var status = 204;
      final api = apiWith(
        MockClient((request) async {
          calls.add('${request.method} ${request.url.path}');
          return http.Response('', status);
        }),
      );

      await api.removePushSubscription('sub-1');
      status = 404;
      await api.removePushSubscription('sub-1');
      expect(calls, <String>[
        'DELETE /notifications/subscriptions/sub-1',
        'DELETE /notifications/subscriptions/sub-1',
      ]);

      status = 500;
      await expectLater(
        api.removePushSubscription('sub-1'),
        throwsA(isA<CortexApiException>().having((e) => e.statusCode, 'statusCode', 500)),
      );
    });

    test('pendingConsent answers the frozen card, null on 404 and throws on other errors',
        () async {
      final calls = <String>[];
      var status = 200;
      final api = apiWith(
        MockClient((request) async {
          calls.add('${request.method} ${request.url.path}');
          if (status == 200) {
            return http.Response(
              jsonEncode(<String, Object?>{
                'session_id': 'session-1',
                'tool_name': 'shell',
                'tool_call_id': 'call-9',
                'question': 'Approve shell to run rm -rf build/cache?',
                'options': <String>['approve', 'approve for this session', 'deny'],
              }),
              200,
            );
          }
          return http.Response(
            jsonEncode(<String, Object?>{
              'detail': <String, Object?>{'error': 'not_found', 'detail': 'No pending consent'},
            }),
            status,
          );
        }),
      );

      final consent = await api.pendingConsent('session-1');
      expect(calls, <String>['GET /sessions/session-1/pending-consent']);
      expect(consent, isNotNull);
      expect(consent!.sessionId, 'session-1');
      expect(consent.toolName, 'shell');
      expect(consent.toolCallId, 'call-9');
      expect(consent.question, 'Approve shell to run rm -rf build/cache?');
      expect(consent.options, <String>['approve', 'approve for this session', 'deny']);

      status = 404;
      expect(await api.pendingConsent('session-1'), isNull);

      status = 500;
      await expectLater(
        api.pendingConsent('session-1'),
        throwsA(isA<CortexApiException>().having((e) => e.statusCode, 'statusCode', 500)),
      );
    });

    test('PushSubscription and PendingConsent parse leniently when fields are missing', () {
      final subscription = PushSubscription.fromJson(<String, dynamic>{});
      expect(subscription.id, '');
      expect(subscription.endpoint, '');
      expect(subscription.deviceLabel, isNull);

      final consent = PendingConsent.fromJson(<String, dynamic>{
        'session_id': 's',
        'options': <Object?>['approve', 42],
      });
      expect(consent.sessionId, 's');
      expect(consent.toolName, '');
      expect(consent.question, '');
      expect(consent.options, <String>['approve']);
      expect(PendingConsent.fromJson(<String, dynamic>{}).options, isEmpty);
    });
  });

  test('Goal model: a result shape carries the message and iterations', () {
    final goal = Goal.fromResultJson(<String, dynamic>{
      'goal_id': 'g1',
      'success': false,
      'message': 'gave up',
      'iterations': 7,
      'error': 'boom',
    });
    expect(goal.status, 'failed');
    expect(goal.isTerminal, isTrue);
    expect(goal.iterations, 7);
    expect(Goal.isResultShape(<String, dynamic>{'goal_id': 'g1'}), isTrue);
    expect(Goal.isResultShape(<String, dynamic>{'id': 'g1'}), isFalse);
  });
}
