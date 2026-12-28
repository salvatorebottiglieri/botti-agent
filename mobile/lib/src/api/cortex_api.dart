/// The Cortex API as this app consumes it.
///
/// Every route here exists today; the app adds none. The transport (an
/// `http.Client`) and the whole interface are injectable so widget tests can
/// run a turn without a server.
library;

import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;

import 'models.dart';
import 'sse.dart';
import 'turn_event.dart';

/// A failed request, with what the server said about it.
class CortexApiException implements Exception {
  const CortexApiException({required this.message, this.statusCode, this.code});

  final String message;

  /// The HTTP status, or null for a transport failure.
  final int? statusCode;

  /// The server's error code when it named one.
  final String? code;

  bool get isNotFound => statusCode == 404;

  bool get isUnauthorized => statusCode == 401;

  @override
  String toString() => statusCode == null
      ? 'CortexApiException: $message'
      : 'CortexApiException($statusCode${code == null ? '' : ', $code'}): $message';
}

/// One decoded SSE frame of a turn, with the server's monotonic seq from the
/// SSE `id:` line when present.
class TurnFrame {
  const TurnFrame({required this.event, this.seq});

  final TurnEvent event;

  /// The per-turn `seq` the server sent as the SSE `id:`, or null when absent.
  final int? seq;
}

/// The routes the app reads.
abstract interface class CortexApi {
  /// `GET /health`. The health route takes no token, but sending it is
  /// harmless, so the same headers are used everywhere.
  Future<Health> health();

  /// `POST /sessions`.
  Future<Session> createSession();

  /// `GET /sessions?limit=`.
  Future<List<Session>> listSessions({int limit});

  /// `GET /sessions/{id}?limit=`.
  Future<SessionConversation> getSession(String sessionId, {int limit});

  /// `POST /sessions/{id}/end`.
  Future<Session> endSession(String sessionId);

  /// `POST /sessions/{id}/resume`.
  Future<Session> resumeSession(String sessionId);

  /// `GET /goals`.
  Future<List<Goal>> listGoals();

  /// `GET /goals/{id}`; the route answers either shape and both are mapped to
  /// [Goal].
  Future<Goal> getGoal(String goalId);

  /// `POST /goals`.
  Future<Goal> createGoal({required String description, String priority});

  /// `GET /admin/minions`: the registered minions, in server order.
  Future<List<Minion>> listMinions();

  /// `GET /admin/minions/{minionId}`: one minion's detail.
  Future<Minion> getMinion(String minionId);

  /// `POST /notifications/subscriptions`: upsert this device's UnifiedPush
  /// endpoint; the same endpoint returns the same subscription and id.
  Future<PushSubscription> registerPushSubscription({required String endpoint, String? deviceLabel});

  /// `DELETE /notifications/subscriptions/{id}`: idempotent — an unknown id is
  /// a 204 no-op.
  Future<void> removePushSubscription(String subscriptionId);

  /// `GET /sessions/{id}/pending-consent`: the answerable pending consent for
  /// the session, or null when there is none / it expired (404).
  Future<PendingConsent?> pendingConsent(String sessionId);

  /// `POST /chat/stream`: one turn, as frames decoded into [TurnFrame]s.
  ///
  /// A non-200 answer is thrown as [CortexApiException] before the first event;
  /// a transport failure mid-stream is thrown into the stream after the events
  /// that already arrived.
  Stream<TurnFrame> streamChat({required String sessionId, required String message});

  /// `GET /chat/stream/resume?session_id=&turn_id=&after=`: replay the frames
  /// after [after] and then the live tail of the same turn.
  Stream<TurnFrame> resumeTurn({required String sessionId, required String turnId, required int after});

  /// Release the underlying client.
  void close();
}

/// The real client: bearer token, JSON bodies, SSE frames.
class HttpCortexApi implements CortexApi {
  HttpCortexApi({
    required String baseUrl,
    required String token,
    http.Client? client,
    Duration requestTimeout = defaultRequestTimeout,
  })  : _baseUri = _normalize(baseUrl),
        _token = token,
        _client = client ?? http.Client(),
        _requestTimeout = requestTimeout;

  /// Every REST call but the stream is bounded by this; a stream is allowed to
  /// stay open for as long as the loop runs.
  static const Duration defaultRequestTimeout = Duration(seconds: 20);

  final Uri _baseUri;
  final String _token;
  final http.Client _client;
  final Duration _requestTimeout;

  Uri get baseUri => _baseUri;

  static Uri _normalize(String baseUrl) {
    final trimmed = baseUrl.trim();
    final withScheme = trimmed.contains('://') ? trimmed : 'https://$trimmed';
    final uri = Uri.parse(withScheme);
    return uri.replace(path: _withoutTrailingSlash(uri.path));
  }

  /// `http://host:8000/` and `http://host:8000` are the same server; the path
  /// is emptied rather than left as a slash, so both normalise to one URI.
  static String _withoutTrailingSlash(String path) {
    if (path == '/' || path.isEmpty) return '';
    return path.endsWith('/') ? path.substring(0, path.length - 1) : path;
  }

  Map<String, String> get _headers => <String, String>{
        'authorization': 'Bearer $_token',
        'accept': 'application/json',
      };

  Uri _uri(String path, [Map<String, String>? query]) {
    final prefix = _baseUri.path;
    return _baseUri.replace(
      path: '$prefix/$path',
      queryParameters: query,
    );
  }

  @override
  Future<Health> health() async {
    final stopwatch = Stopwatch()..start();
    final json = await _getJson('health');
    stopwatch.stop();
    return Health.fromJson(json as Map<String, dynamic>, roundTrip: stopwatch.elapsed);
  }

  @override
  Future<Session> createSession() async {
    final json = await _sendJson('POST', 'sessions');
    return Session.fromJson(json as Map<String, dynamic>);
  }

  @override
  Future<List<Session>> listSessions({int limit = 20}) async {
    final json = await _getJson('sessions', query: {'limit': '$limit'});
    return (json as List)
        .whereType<Map<String, dynamic>>()
        .map(Session.fromJson)
        .toList(growable: false);
  }

  @override
  Future<SessionConversation> getSession(String sessionId, {int limit = 50}) async {
    final json = await _getJson(
      'sessions/$sessionId',
      query: {'limit': '$limit'},
    );
    return SessionConversation.fromJson(json as Map<String, dynamic>);
  }

  @override
  Future<Session> endSession(String sessionId) async {
    final json = await _sendJson('POST', 'sessions/$sessionId/end');
    return Session.fromJson(json as Map<String, dynamic>);
  }

  @override
  Future<Session> resumeSession(String sessionId) async {
    final json = await _sendJson('POST', 'sessions/$sessionId/resume');
    return Session.fromJson(json as Map<String, dynamic>);
  }

  @override
  Future<List<Goal>> listGoals() async {
    final json = await _getJson('goals');
    return (json as List)
        .whereType<Map<String, dynamic>>()
        .map(Goal.fromJson)
        .toList(growable: false);
  }

  @override
  Future<Goal> getGoal(String goalId) async {
    final json = await _getJson('goals/$goalId');
    final map = json as Map<String, dynamic>;
    return Goal.isResultShape(map) ? Goal.fromResultJson(map) : Goal.fromJson(map);
  }

  @override
  Future<Goal> createGoal({required String description, String priority = 'normal'}) async {
    final json = await _sendJson(
      'POST',
      'goals',
      body: {'description': description, 'priority': priority},
    );
    return Goal.fromJson(json as Map<String, dynamic>);
  }

  @override
  Future<List<Minion>> listMinions() async {
    final json = await _getJson('admin/minions');
    return (json as List)
        .whereType<Map<String, dynamic>>()
        .map(Minion.fromJson)
        .toList(growable: false);
  }

  @override
  Future<Minion> getMinion(String minionId) async {
    final json = await _getJson('admin/minions/${Uri.encodeComponent(minionId)}');
    return Minion.fromJson(json as Map<String, dynamic>);
  }

  @override
  @override
  Future<PushSubscription> registerPushSubscription({
    required String endpoint,
    String? deviceLabel,
  }) async {
    final json = await _sendJson(
      'POST',
      'notifications/subscriptions',
      body: <String, Object?>{
        'endpoint': endpoint,
        'device_label': ?deviceLabel,
      },
    );
    return PushSubscription.fromJson(
      json is Map<String, dynamic> ? json : const <String, dynamic>{},
    );
  }

  @override
  Future<void> removePushSubscription(String subscriptionId) async {
    // 204 for both an existing and an unknown id: an Unpair retry converges.
    await _request(
      'DELETE',
      'notifications/subscriptions/$subscriptionId',
      acceptStatus: const <int>{404},
    );
  }

  @override
  Future<PendingConsent?> pendingConsent(String sessionId) async {
    try {
      final json = await _getJson('sessions/$sessionId/pending-consent');
      if (json is! Map<String, dynamic>) return null;
      return PendingConsent.fromJson(json);
    } on CortexApiException catch (e) {
      if (e.isNotFound) return null;
      rethrow;
    }
  }

  @override
  Stream<TurnFrame> streamChat({required String sessionId, required String message}) {
    final request = http.Request('POST', _uri('chat/stream'))
      ..headers.addAll(<String, String>{
        ..._headers,
        'content-type': 'application/json',
        'accept': 'text/event-stream',
        'cache-control': 'no-cache',
      })
      ..body = jsonEncode(<String, Object?>{'message': message, 'session_id': sessionId});
    return _turnFrames(request);
  }

  @override
  Stream<TurnFrame> resumeTurn({
    required String sessionId,
    required String turnId,
    required int after,
  }) {
    final request = http.Request(
      'GET',
      _uri('chat/stream/resume', <String, String>{
        'session_id': sessionId,
        'turn_id': turnId,
        'after': '$after',
      }),
    )..headers.addAll(<String, String>{
        ..._headers,
        'accept': 'text/event-stream',
        'cache-control': 'no-cache',
      });
    return _turnFrames(request);
  }

  /// Send one SSE request and decode its frames, keeping the `id:` seq.
  Stream<TurnFrame> _turnFrames(http.Request request) async* {
    final http.StreamedResponse response;
    try {
      response = await _client.send(request);
    } on http.ClientException catch (e) {
      throw CortexApiException(message: e.message);
    }

    if (response.statusCode != 200) {
      final body = await response.stream.bytesToString();
      throw _errorFrom(response.statusCode, body);
    }

    final parser = SseParser();
    TurnFrame? frameOf(SseFrame frame) {
      final event = decodeTurnEvent(frame);
      if (event == null) return null;
      return TurnFrame(event: event, seq: int.tryParse(frame.id ?? ''));
    }

    await for (final chunk in response.stream.transform(utf8.decoder)) {
      for (final frame in parser.add(chunk)) {
        final decoded = frameOf(frame);
        if (decoded != null) yield decoded;
      }
    }
    for (final frame in parser.close()) {
      final decoded = frameOf(frame);
      if (decoded != null) yield decoded;
    }
  }

  @override
  void close() => _client.close();

  Future<Object?> _getJson(String path, {Map<String, String>? query}) {
    return _request('GET', path, query: query);
  }

  Future<Object?> _sendJson(
    String method,
    String path, {
    Map<String, Object?>? body,
  }) {
    return _request(method, path, body: body);
  }

  Future<Object?> _request(
    String method,
    String path, {
    Map<String, String>? query,
    Map<String, Object?>? body,
    Set<int> acceptStatus = const <int>{},
  }) async {
    final uri = _uri(path, query);
    final request = http.Request(method, uri)..headers.addAll(_headers);
    if (body != null) {
      request.headers['content-type'] = 'application/json';
      request.body = jsonEncode(body);
    }

    final http.Response response;
    try {
      final streamed = await _client.send(request).timeout(_requestTimeout);
      response = await http.Response.fromStream(streamed);
    } on TimeoutException {
      throw const CortexApiException(message: 'The server did not answer in time.');
    } on http.ClientException catch (e) {
      throw CortexApiException(message: e.message);
    }

    final ok = (response.statusCode >= 200 && response.statusCode < 300) ||
        acceptStatus.contains(response.statusCode);
    if (!ok) {
      throw _errorFrom(response.statusCode, response.body);
    }
    if (response.body.isEmpty) return null;
    try {
      return jsonDecode(response.body);
    } on FormatException {
      throw CortexApiException(
        message: 'The server answered with something that is not JSON.',
        statusCode: response.statusCode,
      );
    }
  }

  static CortexApiException _errorFrom(int statusCode, String body) {
    String? code;
    String message = 'HTTP $statusCode';
    try {
      final decoded = jsonDecode(body);
      if (decoded is Map<String, dynamic>) {
        final detail = decoded['detail'];
        if (detail is String) {
          message = detail;
        } else if (detail is Map<String, dynamic>) {
          message = detail['detail'] is String ? detail['detail'] as String : message;
          code = detail['error'] is String ? detail['error'] as String : null;
        }
        if (code == null && decoded['error'] is String) {
          code = decoded['error'] as String;
        }
      }
    } on FormatException {
      if (body.trim().isNotEmpty) message = body.trim();
    }
    return CortexApiException(message: message, statusCode: statusCode, code: code);
  }
}
