/// 按住说话：录音 → /ws/voice → 播放回复音频。松手结束，播放中再点一下打断。
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../../features/voice/data/audio_io.dart';
import '../contract.dart';
import '../rana_client.dart';

class VoiceButton extends StatefulWidget {
  const VoiceButton({
    super.key,
    required this.client,
    required this.conversationId,
  });

  final RanaClient client;
  final String conversationId;

  @override
  State<VoiceButton> createState() => _VoiceButtonState();
}

class _VoiceButtonState extends State<VoiceButton> {
  static const _sampleRate = 24000;

  final AudioCapture _capture = RecordAudioCapture();
  final AudioPlayer _player = FlutterPcmSoundAudioPlayer();
  final MicrophonePermissionGateway _permissions =
      const PermissionHandlerMicrophoneGateway();

  VoiceSocket? _socket;
  StreamSubscription<VoiceMessage>? _subscription;
  bool _recording = false;
  bool _busy = false;

  Future<void> _startRecording() async {
    if (_busy || _recording) return;
    if (!await _permissions.ensureGranted()) {
      _toast('没有麦克风权限');
      return;
    }
    try {
      final socket =
          widget.client.openVoice(widget.conversationId, sampleRate: _sampleRate);
      await socket.connect();
      _socket = socket;
      _subscription = socket.messages.listen(_onMessage);
      await _capture.start(sampleRate: _sampleRate, onData: socket.sendAudio);
      if (!mounted) return;
      setState(() => _recording = true);
    } catch (error) {
      _toast('录音没起来：$error');
    }
  }

  Future<void> _stopRecording() async {
    if (!_recording) return;
    await _capture.stop();
    if (!mounted) return;
    setState(() {
      _recording = false;
      _busy = true;
    });
    _socket?.endUtterance();
  }

  Future<void> _onMessage(VoiceMessage message) async {
    if (!mounted) return;
    switch (message) {
      case VoiceTranscript(:final text):
        if (text.isEmpty) _toast('没听清，再说一次？');
      case VoiceTurnEvent(:final event):
        if (event.kind == 'tool_call') {
          _toast('${event.agent} 正在用 ${event.tool}');
        }
      case VoiceSpeak(:final text, :final audioBase64):
        _toast(text, long: true);
        final Uint8List pcm = base64Decode(audioBase64);
        await _player.prepare(sampleRate: _sampleRate);
        await _player.play(pcm);
      case VoiceSpeakEnd():
        await _finish();
      case VoiceCancelled():
        await _player.stop();
        await _finish();
    }
  }

  Future<void> _finish() async {
    await _subscription?.cancel();
    _subscription = null;
    await _socket?.close();
    _socket = null;
    if (!mounted) return;
    setState(() => _busy = false);
  }

  Future<void> _interrupt() async {
    if (!_busy) return;
    _socket?.cancel();
    await _player.stop();
    await _finish();
  }

  void _toast(String message, {bool long = false}) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          content: Text(message),
          duration: Duration(seconds: long ? 4 : 2),
        ),
      );
  }

  @override
  void dispose() {
    _subscription?.cancel();
    _socket?.close();
    _capture.dispose();
    _player.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onLongPressStart: (_) => _startRecording(),
      onLongPressEnd: (_) => _stopRecording(),
      onTap: _busy ? _interrupt : _startRecording,
      child: CircleAvatar(
        radius: 22,
        backgroundColor: _recording || _busy
            ? Theme.of(context).colorScheme.error
            : Theme.of(context).colorScheme.secondaryContainer,
        child: Icon(
          _recording ? Icons.mic : (_busy ? Icons.stop : Icons.mic_none),
          size: 20,
        ),
      ),
    );
  }
}
