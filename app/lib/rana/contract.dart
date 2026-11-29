/// 契约模型：与服务端 `docs/CONTRACT.md` 一一对应。
///
/// 硬规则：**不认识的 kind / type 一律忽略**，不抛异常——服务端只做向后兼容的新增。
library;

class TurnEvent {
  const TurnEvent({
    required this.kind,
    this.agent = '',
    this.text = '',
    this.tool = '',
    this.detail = '',
  });

  final String kind;
  final String agent;
  final String text;
  final String tool;
  final String detail;

  bool get isTerminal =>
      kind == 'turn_finished' || kind == 'turn_cancelled' || kind == 'turn_failed';

  static TurnEvent? tryParse(Map<String, dynamic> json) {
    final kind = json['kind'];
    if (kind is! String || kind.isEmpty) return null;
    return TurnEvent(
      kind: kind,
      agent: (json['agent'] ?? '') as String,
      text: (json['text'] ?? '') as String,
      tool: (json['tool'] ?? '') as String,
      detail: (json['detail'] ?? '') as String,
    );
  }

  @override
  String toString() => 'TurnEvent($kind, $agent, ${text.isEmpty ? tool : text})';
}

/// `/ws/voice` 下行消息。
sealed class VoiceMessage {
  const VoiceMessage();

  static VoiceMessage? tryParse(Map<String, dynamic> json) {
    switch (json['type']) {
      case 'transcript':
        return VoiceTranscript((json['text'] ?? '') as String);
      case 'event':
        final event = TurnEvent.tryParse(json);
        return event == null ? null : VoiceTurnEvent(event);
      case 'speak':
        return VoiceSpeak(
          text: (json['text'] ?? '') as String,
          audioBase64: (json['audio_base64'] ?? '') as String,
        );
      case 'speak_end':
        return const VoiceSpeakEnd();
      case 'cancelled':
        return const VoiceCancelled();
      default:
        return null;
    }
  }
}

class VoiceTranscript extends VoiceMessage {
  const VoiceTranscript(this.text);
  final String text;
}

class VoiceTurnEvent extends VoiceMessage {
  const VoiceTurnEvent(this.event);
  final TurnEvent event;
}

class VoiceSpeak extends VoiceMessage {
  const VoiceSpeak({required this.text, required this.audioBase64});
  final String text;
  final String audioBase64;
}

class VoiceSpeakEnd extends VoiceMessage {
  const VoiceSpeakEnd();
}

class VoiceCancelled extends VoiceMessage {
  const VoiceCancelled();
}

class TaskInfo {
  const TaskInfo({
    required this.id,
    required this.status,
    required this.prompt,
    this.attempts = 0,
    this.origin = '',
    this.result = '',
    this.lastError,
  });

  final String id;
  final String status;
  final String prompt;
  final int attempts;
  final String origin;
  final String result;
  final String? lastError;

  static TaskInfo fromJson(Map<String, dynamic> json) => TaskInfo(
    id: json['id'] as String,
    status: json['status'] as String,
    prompt: json['prompt'] as String? ?? '',
    attempts: (json['attempts'] as num?)?.toInt() ?? 0,
    origin: json['origin'] as String? ?? '',
    result: json['result'] as String? ?? '',
    lastError: json['last_error'] as String?,
  );
}

class ScheduleInfo {
  const ScheduleInfo({
    required this.id,
    required this.title,
    required this.cron,
    required this.nextRunAt,
    this.enabled = true,
  });

  final String id;
  final String title;
  final String cron;
  final String nextRunAt;
  final bool enabled;

  static ScheduleInfo fromJson(Map<String, dynamic> json) => ScheduleInfo(
    id: json['id'] as String,
    title: json['title'] as String? ?? '',
    cron: json['cron'] as String? ?? '',
    nextRunAt: json['next_run_at'] as String? ?? '',
    enabled: (json['enabled'] as num?)?.toInt() == 1,
  );
}

class ChatResult {
  const ChatResult({
    required this.conversationId,
    required this.reply,
    required this.events,
  });

  final String conversationId;
  final String reply;
  final List<TurnEvent> events;
}
