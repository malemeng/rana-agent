/// 记忆页：看已有记忆、手工补一条。
library;

import 'package:flutter/material.dart';

import '../rana_client.dart';

class MemoriesView extends StatefulWidget {
  const MemoriesView({super.key, required this.client});

  final RanaClient client;

  @override
  State<MemoriesView> createState() => _MemoriesViewState();
}

class _MemoriesViewState extends State<MemoriesView> {
  List<String> _items = const <String>[];
  bool _loading = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final items = await widget.client.memories();
      if (!mounted) return;
      setState(() {
        _items = items;
        _loading = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = '$error';
        _loading = false;
      });
    }
  }

  Future<void> _add() async {
    final controller = TextEditingController();
    final text = await showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('新增记忆'),
        content: TextField(
          controller: controller,
          autofocus: true,
          maxLines: 3,
          decoration: const InputDecoration(hintText: '例如：我对花生过敏'),
        ),
        actions: <Widget>[
          TextButton(
            onPressed: () => Navigator.of(context).pop(),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(controller.text.trim()),
            child: const Text('记住'),
          ),
        ],
      ),
    );
    if (text == null || text.isEmpty) return;
    try {
      await widget.client.addMemory(text);
      await _refresh();
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text('没存上：$error')));
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const Center(child: CircularProgressIndicator());
    return RefreshIndicator(
      onRefresh: _refresh,
      child: ListView(
        padding: const EdgeInsets.all(12),
        children: <Widget>[
          if (_error != null)
            ListTile(
              leading: const Icon(Icons.error_outline),
              title: Text('读不到记忆：$_error'),
            ),
          Row(
            children: <Widget>[
              Text('共 ${_items.length} 条'),
              const Spacer(),
              TextButton.icon(
                onPressed: _add,
                icon: const Icon(Icons.add),
                label: const Text('新增'),
              ),
            ],
          ),
          if (_items.isEmpty) const ListTile(title: Text('还没有记忆条目')),
          for (final item in _items)
            ListTile(
              leading: const Icon(Icons.push_pin_outlined),
              title: Text(item),
            ),
        ],
      ),
    );
  }
}
