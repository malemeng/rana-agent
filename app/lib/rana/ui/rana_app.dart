/// 新 App 骨架：四个页签 + 语音按钮。没有登录、没有目标/审批页——契约里不存在的东西不画。
library;

import 'package:flutter/material.dart';

import '../rana_client.dart';
import 'chat_view.dart';
import 'memories_view.dart';
import 'rana_settings.dart';
import 'tasks_view.dart';

class RanaApp extends StatefulWidget {
  const RanaApp({super.key});

  @override
  State<RanaApp> createState() => _RanaAppState();
}

class _RanaAppState extends State<RanaApp> {
  String _baseUrl = RanaSettings.defaultBaseUrl;
  late RanaClient _client = RanaClient(baseUrl: _baseUrl);
  bool _ready = false;
  int _tab = 0;

  @override
  void initState() {
    super.initState();
    _bootstrap();
  }

  Future<void> _bootstrap() async {
    final url = await RanaSettings.loadBaseUrl();
    if (!mounted) return;
    setState(() {
      _baseUrl = url;
      _client = RanaClient(baseUrl: url);
      _ready = true;
    });
  }

  Future<void> _changeBaseUrl(String value) async {
    await RanaSettings.saveBaseUrl(value);
    if (!mounted) return;
    setState(() {
      _baseUrl = value;
      _client = RanaClient(baseUrl: value);
    });
  }

  @override
  void dispose() {
    _client.close();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (!_ready) {
      return const MaterialApp(
        home: Scaffold(body: Center(child: CircularProgressIndicator())),
      );
    }
    final pages = <Widget>[
      ChatView(client: _client, baseUrl: _baseUrl),
      TasksView(client: _client),
      MemoriesView(client: _client),
      _ServerSettingsView(
        baseUrl: _baseUrl,
        client: _client,
        onChange: _changeBaseUrl,
      ),
    ];

    return MaterialApp(
      title: 'Rana',
      theme: ThemeData(
        colorSchemeSeed: const Color(0xFF3F7D58),
        useMaterial3: true,
      ),
      home: Scaffold(
        appBar: AppBar(
          title: Text(const <String>['会话', '任务', '记忆', '设置'][_tab]),
        ),
        body: pages[_tab],
        bottomNavigationBar: NavigationBar(
          selectedIndex: _tab,
          onDestinationSelected: (index) => setState(() => _tab = index),
          destinations: const <NavigationDestination>[
            NavigationDestination(icon: Icon(Icons.chat_bubble_outline), label: '会话'),
            NavigationDestination(icon: Icon(Icons.task_alt_outlined), label: '任务'),
            NavigationDestination(icon: Icon(Icons.psychology_outlined), label: '记忆'),
            NavigationDestination(icon: Icon(Icons.settings_outlined), label: '设置'),
          ],
        ),
      ),
    );
  }
}

class _ServerSettingsView extends StatefulWidget {
  const _ServerSettingsView({
    required this.baseUrl,
    required this.client,
    required this.onChange,
  });

  final String baseUrl;
  final RanaClient client;
  final Future<void> Function(String) onChange;

  @override
  State<_ServerSettingsView> createState() => _ServerSettingsViewState();
}

class _ServerSettingsViewState extends State<_ServerSettingsView> {
  late final TextEditingController _controller =
      TextEditingController(text: widget.baseUrl);
  String _status = '';

  Future<void> _save() async {
    await widget.onChange(_controller.text);
    setState(() => _status = '已保存');
  }

  Future<void> _test() async {
    setState(() => _status = '连接中…');
    try {
      await widget.client.health();
      if (!mounted) return;
      setState(() => _status = '连接正常');
    } catch (error) {
      if (!mounted) return;
      setState(() => _status = '连不上：$error');
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.all(16),
      children: <Widget>[
        TextField(
          controller: _controller,
          decoration: const InputDecoration(
            labelText: '服务地址',
            helperText: '模拟器用 http://10.0.2.2:8088，真机填 NAS 的地址',
          ),
        ),
        const SizedBox(height: 12),
        Row(
          children: <Widget>[
            FilledButton(onPressed: _save, child: const Text('保存')),
            const SizedBox(width: 12),
            OutlinedButton(onPressed: _test, child: const Text('测试连接')),
          ],
        ),
        const SizedBox(height: 8),
        Text(_status),
      ],
    );
  }
}
