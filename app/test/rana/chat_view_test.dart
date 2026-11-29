import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:personal_agent/rana/contract.dart';
import 'package:personal_agent/rana/rana_client.dart';
import 'package:personal_agent/rana/ui/chat_view.dart';

class FakeChatSocket implements ChatSocket {
  final StreamController<TurnEvent> controller =
      StreamController<TurnEvent>.broadcast();
  final List<String> sent = <String>[];
  bool cancelled = false;
  bool closed = false;

  @override
  Future<void> connect() async {}

  @override
  Stream<TurnEvent> get events => controller.stream;

  @override
  void sendText(String text) => sent.add(text);

  @override
  void cancel() => cancelled = true;

  @override
  Future<void> close() async {
    closed = true;
    await controller.close();
  }
}

class FakeVoiceSocket implements VoiceSocket {
  final StreamController<VoiceMessage> controller =
      StreamController<VoiceMessage>.broadcast();
  final List<Uint8List> audio = <Uint8List>[];
  bool ended = false;

  @override
  Future<void> connect() async {}

  @override
  Stream<VoiceMessage> get messages => controller.stream;

  @override
  void sendAudio(Uint8List pcm) => audio.add(pcm);

  @override
  void endUtterance() => ended = true;

  @override
  void cancel() {}

  @override
  Future<void> close() async => controller.close();
}

class FakeClient extends RanaClient {
  FakeClient() : super(baseUrl: 'http://fake');

  final FakeChatSocket chatSocket = FakeChatSocket();

  @override
  ChatSocket openChat(String conversationId) => chatSocket;

  @override
  VoiceSocket openVoice(String conversationId, {int sampleRate = 24000}) =>
      FakeVoiceSocket();
}

void main() {
  testWidgets('发送消息后，事件流会填充助手气泡', (tester) async {
    final client = FakeClient();
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(body: ChatView(client: client, baseUrl: 'http://fake')),
      ),
    );

    await tester.enterText(find.byType(TextField).first, '列一下文件');
    await tester.tap(find.byTooltip('发送'));
    await tester.pump();

    expect(client.chatSocket.sent, <String>['列一下文件']);
    expect(find.text('列一下文件'), findsOneWidget);

    client.chatSocket.controller.add(
      const TurnEvent(kind: 'tool_call', agent: '管家', tool: '派给执行员'),
    );
    client.chatSocket.controller.add(
      const TurnEvent(kind: 'text_delta', agent: '管家', text: '好，我去办。'),
    );
    await tester.pump();
    expect(find.textContaining('好，我去办。'), findsOneWidget);

    client.chatSocket.controller.add(
      const TurnEvent(kind: 'turn_finished', agent: '管家', text: '工作区是空的。'),
    );
    await tester.pump();
    expect(find.text('工作区是空的。'), findsOneWidget);
  });

  testWidgets('运行中显示停止按钮，点了会发 cancel', (tester) async {
    final client = FakeClient();
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(body: ChatView(client: client, baseUrl: 'http://fake')),
      ),
    );

    await tester.enterText(find.byType(TextField).first, '跑个命令');
    await tester.tap(find.byTooltip('发送'));
    await tester.pump();

    expect(find.byTooltip('打断'), findsOneWidget);
    await tester.tap(find.byTooltip('打断'));
    await tester.pump();
    expect(client.chatSocket.cancelled, isTrue);
  });
}
