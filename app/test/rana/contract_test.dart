import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:personal_agent/rana/contract.dart';
import 'package:personal_agent/rana/rana_client.dart';

void main() {
  group('TurnEvent', () {
    test('解析契约里的五个字段', () {
      final event = TurnEvent.tryParse(jsonDecode(
        '{"kind":"tool_call","agent":"执行员","text":"","tool":"write_file",'
        '"detail":"{\\"path\\":\\"a.md\\"}"}',
      ) as Map<String, dynamic>);
      expect(event, isNotNull);
      expect(event!.kind, 'tool_call');
      expect(event.agent, '执行员');
      expect(event.tool, 'write_file');
      expect(event.isTerminal, isFalse);
    });

    test('缺字段用空串兜底，不抛异常', () {
      final event = TurnEvent.tryParse(<String, dynamic>{'kind': 'turn_finished'});
      expect(event!.text, isEmpty);
      expect(event.isTerminal, isTrue);
    });

    test('没有 kind 直接忽略', () {
      expect(TurnEvent.tryParse(<String, dynamic>{'type': 'x'}), isNull);
    });
  });

  group('VoiceMessage', () {
    test('四类下行消息', () {
      expect(
        VoiceMessage.tryParse(<String, dynamic>{'type': 'transcript', 'text': '你好'}),
        isA<VoiceTranscript>(),
      );
      final speak = VoiceMessage.tryParse(<String, dynamic>{
        'type': 'speak',
        'text': '好的',
        'audio_base64': 'AAAA',
      });
      expect(speak, isA<VoiceSpeak>());
      expect((speak! as VoiceSpeak).audioBase64, 'AAAA');
      expect(VoiceMessage.tryParse(<String, dynamic>{'type': 'speak_end'}),
          isA<VoiceSpeakEnd>());
      expect(VoiceMessage.tryParse(<String, dynamic>{'type': 'cancelled'}),
          isA<VoiceCancelled>());
    });

    test('未知 type 忽略而不是崩', () {
      expect(VoiceMessage.tryParse(<String, dynamic>{'type': 'thinking'}), isNull);
    });
  });

  group('RanaClient', () {
    test('baseUrl 归一化：去尾斜杠、剥掉 /api/v1', () {
      expect(RanaClient(baseUrl: 'http://nas:8088/api/v1/').baseUrl,
          'http://nas:8088');
      expect(RanaClient(baseUrl: 'http://nas:8088/').baseUrl, 'http://nas:8088');
    });

    test('任务与日程模型能从 JSON 还原', () {
      final task = TaskInfo.fromJson(<String, dynamic>{
        'id': 't1',
        'status': 'done',
        'prompt': '写文件',
        'attempts': 1,
        'origin': 'api',
        'result': 'ok',
        'last_error': null,
      });
      expect(task.status, 'done');
      expect(task.lastError, isNull);

      final schedule = ScheduleInfo.fromJson(<String, dynamic>{
        'id': 's1',
        'title': '早报',
        'cron': '0 8 * * *',
        'next_run_at': '2026-11-30T00:00:00+00:00',
        'enabled': 1,
      });
      expect(schedule.enabled, isTrue);
    });
  });
}
