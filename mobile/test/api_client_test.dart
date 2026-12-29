/// The HTTP client: request shape, per-route parsing and the streaming turn.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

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

  group('minions', () {
    test('Minion.fromJson parses a full row and null/missing fields leniently', () {
      final full = Minion.fromJson(<String, dynamic>{
        'id': 'uuid-not-modelled',
        'minion_id': 'laptop-minion',
        'minion_type': 'laptop',
        'minion_version': '0.2.0',
        'state': 'online',
        'registered_at': '2026-01-01T10:00:00Z',
        'last_heartbeat_at': '2026-01-01T10:02:00Z',
        'last_known_ip': '192.168.1.5',
        'metadata': <String, Object?>{'host': 'laptop', 'sensors': <String>['screen']},
        'unexpected': true,
      });
      expect(full.minionId, 'laptop-minion');
      expect(full.minionType, 'laptop');
      expect(full.minionVersion, '0.2.0');
      expect(full.state, 'online');
      expect(full.registeredAt, DateTime.parse('2026-01-01T10:00:00Z'));
      expect(full.lastHeartbeatAt, DateTime.parse('2026-01-01T10:02:00Z'));
      expect(full.lastKnownIp, '192.168.1.5');
      expect(full.metadata, <String, Object?>{
        'host': 'laptop',
        'sensors': <String>['screen'],
      });

      final partial = Minion.fromJson(<String, dynamic>{
        'minion_id': 'phone-minion',
        'minion_type': 'phone',
        'minion_version': null,
        'last_heartbeat_at': null,
        'last_known_ip': null,
      });
      expect(partial.minionVersion, isNull);
      expect(partial.state, 'unknown');
      expect(partial.registeredAt, isNull);
      expect(partial.lastHeartbeatAt, isNull);
      expect(partial.lastKnownIp, isNull);
      expect(partial.metadata, isEmpty);

      final missing = Minion.fromJson(<String, dynamic>{});
      expect(missing.minionId, '');
      expect(missing.minionType, '');
      expect(missing.state, 'unknown');
      expect(missing.metadata, isEmpty);
    });

    test('listMinions GETs /admin/minions with bearer and base path in server order',
        () async {
      final seen = <http.Request>[];
      final api = apiWith(
        MockClient((request) async {
          seen.add(request);
          return http.Response(
            jsonEncode(<Object?>[
              <String, Object?>{
                'id': 'uuid-1',
                'minion_id': 'laptop-minion',
                'minion_type': 'laptop',
                'minion_version': '0.2.0',
                'state': 'online',
                'registered_at': '2026-01-01T10:00:00Z',
                'last_heartbeat_at': '2026-01-01T10:02:00Z',
                'last_known_ip': '192.168.1.5',
                'metadata': <String, Object?>{'host': 'laptop'},
              },
              <String, Object?>{
                'id': 'uuid-2',
                'minion_id': 'phone-minion',
                'minion_type': 'phone',
                'minion_version': null,
                'state': 'offline',
                'registered_at': '2026-01-01T10:00:00Z',
                'last_heartbeat_at': null,
                'last_known_ip': null,
                'metadata': null,
              },
            ]),
            200,
          );
        }),
        baseUrl: 'https://cortex.example.test/cortex/',
      );

      final minions = await api.listMinions();
      expect(seen, hasLength(1));
      expect(seen.single.method, 'GET');
      expect(seen.single.url.toString(), 'https://cortex.example.test/cortex/admin/minions');
      expect(seen.single.headers['authorization'], 'Bearer ctx_test');
      expect(minions.map((m) => m.minionId), <String>['laptop-minion', 'phone-minion']);
      expect(minions.first.minionVersion, '0.2.0');
      expect(minions.first.lastKnownIp, '192.168.1.5');
      expect(minions.first.metadata['host'], 'laptop');
      expect(minions.last.minionVersion, isNull);
      expect(minions.last.lastHeartbeatAt, isNull);
      expect(minions.last.lastKnownIp, isNull);
      expect(minions.last.metadata, isEmpty);
    });

    test('getMinion GETs /admin/minions/<encoded id> and parses the detail', () async {
      final seen = <http.Request>[];
      final api = apiWith(
        MockClient((request) async {
          seen.add(request);
          return http.Response(
            jsonEncode(<String, Object?>{
              'id': 'uuid-1',
              'minion_id': 'a b/c',
              'minion_type': 'phone',
              'minion_version': '1.0.0',
              'state': 'offline',
              'registered_at': '2026-01-01T10:00:00Z',
              'last_heartbeat_at': null,
              'last_known_ip': null,
              'metadata': <String, Object?>{'note': 'edge'},
            }),
            200,
          );
        }),
      );

      final minion = await api.getMinion('a b/c');
      expect(seen, hasLength(1));
      expect(seen.single.method, 'GET');
      expect(seen.single.url.toString(), 'http://10.0.2.2:8000/admin/minions/a%20b%2Fc');
      expect(seen.single.headers['authorization'], 'Bearer ctx_test');
      expect(minion.minionId, 'a b/c');
      expect(minion.minionType, 'phone');
      expect(minion.minionVersion, '1.0.0');
      expect(minion.state, 'offline');
      expect(minion.metadata['note'], 'edge');
    });

    test('minion error envelopes become CortexApiException with the server detail', () async {
      final cases = <({int status, String code, String message})>[
        (status: 404, code: 'not_found', message: 'Minion not found'),
        (status: 401, code: 'unauthorized', message: 'Invalid API token'),
        (status: 500, code: 'internal_error', message: 'Internal Server Error'),
      ];
      for (final c in cases) {
        final api = apiWith(
          MockClient(
            (request) async => http.Response(
              jsonEncode(<String, Object?>{
                'detail': <String, Object?>{'error': c.code, 'detail': c.message},
              }),
              c.status,
            ),
          ),
        );
        await expectLater(
          api.listMinions(),
          throwsA(
            isA<CortexApiException>()
                .having((e) => e.statusCode, 'statusCode', c.status)
                .having((e) => e.code, 'code', c.code)
                .having((e) => e.message, 'message', c.message),
          ),
        );
        await expectLater(
          api.getMinion('laptop-minion'),
          throwsA(
            isA<CortexApiException>()
                .having((e) => e.statusCode, 'statusCode', c.status)
                .having((e) => e.code, 'code', c.code)
                .having((e) => e.message, 'message', c.message),
          ),
        );
      }
    });

    test('read-only guard: every minions request is a GET under /admin/minions with no token or config path',
        () async {
      final recorded = <String>[];
      final api = apiWith(
        MockClient((request) async {
          recorded.add('${request.method} ${request.url.path}');
          if (request.url.path.endsWith('/admin/minions')) {
            return http.Response('[]', 200);
          }
          return http.Response(
            jsonEncode(<String, Object?>{
              'minion_id': 'laptop-minion',
              'minion_type': 'laptop',
              'state': 'online',
            }),
            200,
          );
        }),
      );
      await api.listMinions();
      await api.getMinion('laptop-minion');
      expect(recorded, isNotEmpty);
      expect(recorded, hasLength(2));
      expect(recorded.every((r) => r.startsWith('GET /admin/minions')), isTrue);
      expect(
        recorded.any((r) => RegExp(r'/(token|config)(/|$)').hasMatch(r)),
        isFalse,
        reason: 'write routes ${recorded.join(', ')}',
      );
    });

    test('CortexApi declares only the two read minion methods and no write minion path', () {
      final source = File('lib/src/api/cortex_api.dart').readAsStringSync();
      final start = source.indexOf('abstract interface class CortexApi');
      final end = source.indexOf('\n}', start);
      final interfaceSource = source.substring(start, end);
      final minionMethods = RegExp(r'\b(\w*[Mm]inion\w*)\s*\(')
          .allMatches(interfaceSource)
          .map((match) => match.group(1)!)
          .toSet();
      expect(minionMethods, <String>{'listMinions', 'getMinion'});
      final adminPathLines = source
          .split('\n')
          .map((line) => line.split('//').first)
          .where((line) => line.contains('admin/minions'))
          .toList(growable: false);
      expect(adminPathLines, isNotEmpty);
      for (final line in adminPathLines) {
        expect(line, isNot(contains('token')), reason: line);
        expect(line, isNot(contains('config')), reason: line);
      }
    });
  });

  group('conversation tool fields', () {
    test('ChatMessage.fromJson parses tool_calls into ToolCall and keeps tool_call_id', () {
      final assistant = ChatMessage.fromJson(<String, dynamic>{
        'id': 'm2',
        'role': 'assistant',
        'content': '',
        'tool_calls': <Object?>[
          <String, dynamic>{
            'id': 'call_1',
            'name': 'file_read',
            'arguments': <String, dynamic>{'path': 'README.md', 'limit': 5},
          },
          <String, dynamic>{
            'id': 'call_2',
            'name': 'shell',
            'arguments': '{"command":"ls -la"}',
          },
        ],
      });

      expect(assistant.toolCalls, hasLength(2));
      expect(assistant.toolCalls[0].id, 'call_1');
      expect(assistant.toolCalls[0].name, 'file_read');
      expect(assistant.toolCalls[0].arguments, <String, Object?>{
        'path': 'README.md',
        'limit': 5,
      });
      expect(assistant.toolCalls[1].id, 'call_2');
      expect(assistant.toolCalls[1].name, 'shell');
      expect(assistant.toolCalls[1].arguments, <String, Object?>{
        'command': 'ls -la',
      });
      expect(assistant.toolCallId, isNull);

      final result = ChatMessage.fromJson(<String, dynamic>{
        'id': 'm3',
        'role': 'tool_result',
        'content': 'hello',
        'tool_call_id': 'call_1',
      });
      expect(result.isToolResult, isTrue);
      expect(result.toolCallId, 'call_1');
      expect(result.toolCalls, isEmpty);
    });

    test('ChatMessage.fromJson is lenient when tool fields are missing or malformed', () {
      final plain = ChatMessage.fromJson(<String, dynamic>{
        'id': 'm1',
        'role': 'user',
        'content': 'hi',
      });
      expect(plain.toolCalls, isEmpty);
      expect(plain.toolCallId, isNull);

      final nonList = ChatMessage.fromJson(<String, dynamic>{
        'id': 'm2',
        'role': 'assistant',
        'content': 'answer',
        'tool_calls': 'not a list',
        'tool_call_id': 7,
      });
      expect(nonList.toolCalls, isEmpty);
      expect(nonList.toolCallId, isNull);

      final malformed = ChatMessage.fromJson(<String, dynamic>{
        'id': 'm3',
        'role': 'assistant',
        'content': '',
        'tool_calls': <Object?>[
          'string entry',
          42,
          <String, dynamic>{'id': 'ok', 'name': 'file_read', 'arguments': 'not json'},
          <String, dynamic>{'name': 'shell'},
          <String, dynamic>{'id': 'call_3', 'name': 'web', 'arguments': <Object?>[1, 2]},
          <String, dynamic>{'id': 'call_4', 'name': 'calc', 'arguments': null},
        ],
        'tool_call_id': '',
      });
      expect(
        malformed.toolCalls.map((call) => call.id).toList(growable: false),
        <String>['ok', '', 'call_3', 'call_4'],
      );
      expect(malformed.toolCalls[0].arguments, isEmpty);
      expect(malformed.toolCalls[1].name, 'shell');
      expect(malformed.toolCalls[1].arguments, isEmpty);
      expect(malformed.toolCalls[2].arguments, isEmpty);
      expect(malformed.toolCalls[3].arguments, isEmpty);
      expect(malformed.toolCallId, isNull);
    });

    test('ToolCall.fromJson decodes object-string arguments and falls back to an empty map', () {
      final decoded = ToolCall.fromJson(<String, dynamic>{
        'id': 'c1',
        'name': 'file_read',
        'arguments': '{"path":"a b.md"}',
      });
      expect(decoded.id, 'c1');
      expect(decoded.name, 'file_read');
      expect(decoded.arguments, <String, Object?>{'path': 'a b.md'});

      for (final raw in <Object?>['[1,2]', '{not json', 42, null]) {
        final call = ToolCall.fromJson(<String, dynamic>{
          'id': 'c2',
          'name': 'web',
          'arguments': raw,
        });
        expect(call.arguments, isEmpty, reason: 'arguments: $raw');
      }

      final missing = ToolCall.fromJson(const <String, dynamic>{});
      expect(missing.id, '');
      expect(missing.name, '');
      expect(missing.arguments, isEmpty);
    });
  });
}
