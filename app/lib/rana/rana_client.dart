/// 新契约客户端：只依赖 dio + web_socket_channel，不含鉴权（v1 内网直连）。
///
/// 与旧 `core/network/api_client.dart` 的区别：没有 JWT、没有 refresh、没有 goals/approvals；
/// 会话事件一律是 [TurnEvent]。
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

import 'contract.dart';

class RanaClient {
  RanaClient({required String baseUrl, Dio? dio})
    : _baseUrl = _normalize(baseUrl),
      _dio =
          dio ??
          Dio(
            BaseOptions(
              baseUrl: _normalize(baseUrl),
              connectTimeout: const Duration(seconds: 10),
              receiveTimeout: const Duration(seconds: 300),
            ),
          );

  final String _baseUrl;
  final Dio _dio;

  String get baseUrl => _baseUrl;

  static String _normalize(String value) {
    var url = value.trim();
    while (url.endsWith('/')) {
      url = url.substring(0, url.length - 1);
    }
    if (url.endsWith('/api/v1')) {
      url = url.substring(0, url.length - '/api/v1'.length);
    }
    return url;
  }

  Uri _ws(String path, Map<String, String> query) {
    final http = Uri.parse(_baseUrl);
    return http.replace(
      scheme: http.scheme == 'https' ? 'wss' : 'ws',
      path: path,
      queryParameters: query,
    );
  }

  Future<void> health() async {
    await _dio.get<Map<String, dynamic>>('/healthz');
  }

  // ---- 会话 ----

  Future<ChatResult> chat({
    required String conversationId,
    required String text,
  }) async {
    final response = await _dio.post<Map<String, dynamic>>(
      '/api/v1/chat',
      data: <String, dynamic>{'conversation_id': conversationId, 'text': text},
    );
    final data = response.data ?? const <String, dynamic>{};
    final events = ((data['events'] as List<dynamic>?) ?? const <dynamic>[])
        .whereType<Map<String, dynamic>>()
        .map(TurnEvent.tryParse)
        .whereType<TurnEvent>()
        .toList(growable: false);
    return ChatResult(
      conversationId: data['conversation_id'] as String? ?? conversationId,
      reply: data['reply'] as String? ?? '',
      events: events,
    );
  }

  ChatSocket openChat(String conversationId) => RanaChatSocket(
    _ws('/ws/chat', <String, String>{'conversation_id': conversationId}),
  );

  VoiceSocket openVoice(String conversationId, {int sampleRate = 24000}) =>
      RanaVoiceSocket(
        _ws('/ws/voice', <String, String>{
          'conversation_id': conversationId,
          'sample_rate': '$sampleRate',
        }),
      );

  // ---- 记忆 ----

  Future<List<String>> memories({int k = 50}) async {
    final response = await _dio.get<Map<String, dynamic>>(
      '/api/v1/memories',
      queryParameters: <String, dynamic>{'k': k},
    );
    return ((response.data?['items'] as List<dynamic>?) ?? const <dynamic>[])
        .cast<String>();
  }

  Future<int> addMemory(String content) async {
    final response = await _dio.post<Map<String, dynamic>>(
      '/api/v1/memories',
      data: <String, dynamic>{'content': content},
    );
    return (response.data?['count'] as num?)?.toInt() ?? 0;
  }

  // ---- 任务与日程 ----

  Future<List<TaskInfo>> tasks({String? status, int limit = 50}) async {
    final response = await _dio.get<Map<String, dynamic>>(
      '/api/v1/tasks',
      queryParameters: <String, dynamic>{
        if (status != null) 'status': status,
        'limit': limit,
      },
    );
    return ((response.data?['items'] as List<dynamic>?) ?? const <dynamic>[])
        .whereType<Map<String, dynamic>>()
        .map(TaskInfo.fromJson)
        .toList(growable: false);
  }

  Future<TaskInfo> addTask(
    String prompt, {
    String conversationId = 'tasks',
    int priority = 0,
    String? idempotencyKey,
  }) async {
    final response = await _dio.post<Map<String, dynamic>>(
      '/api/v1/tasks',
      data: <String, dynamic>{
        'prompt': prompt,
        'conversation_id': conversationId,
        'priority': priority,
        if (idempotencyKey != null) 'idempotency_key': idempotencyKey,
      },
    );
    final data = response.data ?? const <String, dynamic>{};
    return TaskInfo(
      id: data['id'] as String,
      status: data['status'] as String? ?? 'queued',
      prompt: prompt,
    );
  }

  Future<String> cancelTask(String taskId) async {
    final response = await _dio.post<Map<String, dynamic>>(
      '/api/v1/tasks/$taskId/cancel',
    );
    return response.data?['status'] as String? ?? '';
  }

  Future<List<ScheduleInfo>> schedules() async {
    final response = await _dio.get<Map<String, dynamic>>('/api/v1/schedules');
    return ((response.data?['items'] as List<dynamic>?) ?? const <dynamic>[])
        .whereType<Map<String, dynamic>>()
        .map(ScheduleInfo.fromJson)
        .toList(growable: false);
  }

  Future<ScheduleInfo> addSchedule({
    required String title,
    required String prompt,
    required String cron,
    String timezone = 'Asia/Shanghai',
  }) async {
    final response = await _dio.post<Map<String, dynamic>>(
      '/api/v1/schedules',
      data: <String, dynamic>{
        'title': title,
        'prompt': prompt,
        'cron': cron,
        'timezone': timezone,
      },
    );
    return ScheduleInfo.fromJson(response.data ?? const <String, dynamic>{});
  }

  void close() => _dio.close(force: true);
}

/// 会话通道：抽成接口，界面层不关心底层是 WebSocket 还是替身（测试用）。
abstract class ChatSocket {
  Future<void> connect();

  Stream<TurnEvent> get events;
  void sendText(String text);
  void cancel();
  Future<void> close();
}

/// 语音通道：上行 PCM16 二进制帧，下行 [VoiceMessage]。
abstract class VoiceSocket {
  Future<void> connect();

  Stream<VoiceMessage> get messages;
  void sendAudio(Uint8List pcm);
  void endUtterance();
  void cancel();
  Future<void> close();
}

class RanaChatSocket implements ChatSocket {
  RanaChatSocket(this._uri);

  final Uri _uri;
  WebSocketChannel? _channel;
  final _events = StreamController<TurnEvent>.broadcast();

  @override
  Stream<TurnEvent> get events => _events.stream;
  int? get closeCode => _channel?.closeCode;

  @override
  Future<void> connect() async {
    final channel = WebSocketChannel.connect(_uri);
    _channel = channel;
    await channel.ready;
    channel.stream.listen((dynamic data) {
      final text = data is String ? data : utf8.decode(data as List<int>);
      final json = jsonDecode(text);
      if (json is Map<String, dynamic>) {
        final event = TurnEvent.tryParse(json);
        if (event != null) _events.add(event);
      }
    }, onDone: _events.close, onError: _events.addError, cancelOnError: false);
  }

  @override
  void sendText(String text) =>
      _channel?.sink.add(jsonEncode(<String, dynamic>{'type': 'text', 'text': text}));

  @override
  void cancel() =>
      _channel?.sink.add(jsonEncode(<String, dynamic>{'type': 'cancel'}));

  @override
  Future<void> close() async {
    await _channel?.sink.close();
    if (!_events.isClosed) await _events.close();
  }
}

class RanaVoiceSocket implements VoiceSocket {
  RanaVoiceSocket(this._uri);

  final Uri _uri;
  WebSocketChannel? _channel;
  final _messages = StreamController<VoiceMessage>.broadcast();

  @override
  Stream<VoiceMessage> get messages => _messages.stream;

  @override
  Future<void> connect() async {
    final channel = WebSocketChannel.connect(_uri);
    _channel = channel;
    await channel.ready;
    channel.stream.listen((dynamic data) {
      if (data is List<int>) return; // 上行才发二进制
      final json = jsonDecode(data as String);
      if (json is Map<String, dynamic>) {
        final message = VoiceMessage.tryParse(json);
        if (message != null) _messages.add(message);
      }
    }, onDone: _messages.close, onError: _messages.addError, cancelOnError: false);
  }

  @override
  void sendAudio(Uint8List pcm) => _channel?.sink.add(pcm);

  @override
  void endUtterance() =>
      _channel?.sink.add(jsonEncode(<String, dynamic>{'type': 'end'}));

  @override
  void cancel() =>
      _channel?.sink.add(jsonEncode(<String, dynamic>{'type': 'cancel'}));

  @override
  Future<void> close() async {
    await _channel?.sink.close();
    if (!_messages.isClosed) await _messages.close();
  }
}
