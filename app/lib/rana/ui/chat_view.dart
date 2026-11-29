/// 会话页：文本输入 + 流式事件 + 打断 + 语音按钮。
library;

import 'dart:async';

import 'package:flutter/material.dart';

import '../contract.dart';
import '../rana_client.dart';
import 'voice_button.dart';

class ChatMessage {
  ChatMessage({required this.fromUser, this.text = ''});
  final bool fromUser;
  String text;
  bool streaming = false;
}

class ChatView extends StatefulWidget {
  const ChatView({super.key, required this.client, required this.baseUrl});

  final RanaClient client;
  final String baseUrl;

  @override
  State<ChatView> createState() => _ChatViewState();
}

class _ChatViewState extends State<ChatView> {
  final TextEditingController _input = TextEditingController();
  final List<ChatMessage> _messages = <ChatMessage>[];
  final List<String> _progress = <String>[];
  ChatSocket? _socket;
  ChatMessage? _streaming;
  bool _busy = false;
  final String _conversationId = 'app-default';

  Future<ChatSocket> _ensureSocket() async {
    final existing = _socket;
    if (existing != null) return existing;
    final socket = widget.client.openChat(_conversationId);
    _socket = socket;
    await socket.connect();
    socket.events.listen(_onEvent);
    return socket;
  }

  void _onEvent(TurnEvent event) {
    if (!mounted) return;
    setState(() {
      switch (event.kind) {
        case 'tool_call':
          _progress.add('${event.agent} → ${event.tool}');
        case 'text_delta':
          if (event.agent.isEmpty || event.agent == '管家') {
            _streaming ??= ChatMessage(fromUser: false)..streaming = true;
            _streaming!.text += event.text;
            if (!_messages.contains(_streaming)) _messages.add(_streaming!);
          }
        case 'turn_finished':
          if (_streaming != null) {
            _streaming!.streaming = false;
            if (event.text.isNotEmpty) _streaming!.text = event.text;
          } else if (event.text.isNotEmpty) {
            _messages.add(ChatMessage(fromUser: false, text: event.text));
          }
          _finishTurn();
        case 'turn_cancelled':
          if (_streaming != null) _streaming!.streaming = false;
          _messages.add(ChatMessage(fromUser: false, text: '（已打断）'));
          _finishTurn();
        case 'turn_failed':
          _messages.add(ChatMessage(fromUser: false, text: '出错了：${event.detail}'));
          _finishTurn();
      }
    });
  }

  void _finishTurn() {
    _streaming = null;
    _busy = false;
    _progress.clear();
  }

  Future<void> _send() async {
    final text = _input.text.trim();
    if (text.isEmpty || _busy) return;
    _input.clear();
    setState(() {
      _messages.add(ChatMessage(fromUser: true, text: text));
      _busy = true;
    });
    try {
      final socket = await _ensureSocket();
      socket.sendText(text);
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _messages.add(ChatMessage(fromUser: false, text: '连不上服务：$error'));
        _busy = false;
      });
    }
  }

  void _cancel() {
    _socket?.cancel();
  }

  @override
  void dispose() {
    _socket?.close();
    _input.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      children: <Widget>[
        if (_progress.isNotEmpty)
          Container(
            width: double.infinity,
            color: Theme.of(context).colorScheme.surfaceContainerHighest,
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
            child: Text(
              _progress.last,
              style: Theme.of(context).textTheme.bodySmall,
              overflow: TextOverflow.ellipsis,
            ),
          ),
        Expanded(
          child: ListView.builder(
            padding: const EdgeInsets.all(12),
            itemCount: _messages.length,
            itemBuilder: (context, index) {
              final message = _messages[index];
              return Align(
                alignment:
                    message.fromUser ? Alignment.centerRight : Alignment.centerLeft,
                child: Container(
                  margin: const EdgeInsets.symmetric(vertical: 4),
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                  constraints: const BoxConstraints(maxWidth: 320),
                  decoration: BoxDecoration(
                    color: message.fromUser
                        ? Theme.of(context).colorScheme.primaryContainer
                        : Theme.of(context).colorScheme.surfaceContainerHigh,
                    borderRadius: BorderRadius.circular(12),
                  ),
                  child: Text(
                    message.streaming ? '${message.text}…' : message.text,
                  ),
                ),
              );
            },
          ),
        ),
        SafeArea(
          top: false,
          child: Padding(
            padding: const EdgeInsets.fromLTRB(12, 4, 12, 8),
            child: Row(
              children: <Widget>[
                Expanded(
                  child: TextField(
                    controller: _input,
                    minLines: 1,
                    maxLines: 4,
                    textInputAction: TextInputAction.send,
                    onSubmitted: (_) => _send(),
                    decoration: const InputDecoration(
                      hintText: '说点什么…',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                if (_busy)
                  IconButton.filledTonal(
                    onPressed: _cancel,
                    icon: const Icon(Icons.stop),
                    tooltip: '打断',
                  )
                else
                  IconButton.filled(
                    onPressed: _send,
                    icon: const Icon(Icons.send),
                    tooltip: '发送',
                  ),
                const SizedBox(width: 4),
                VoiceButton(client: widget.client, conversationId: _conversationId),
              ],
            ),
          ),
        ),
      ],
    );
  }
}
