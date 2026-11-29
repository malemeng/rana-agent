/// 任务页：投递任务、看状态、取消；日程列表与新建。
library;

import 'package:flutter/material.dart';

import '../contract.dart';
import '../rana_client.dart';

class TasksView extends StatefulWidget {
  const TasksView({super.key, required this.client});

  final RanaClient client;

  @override
  State<TasksView> createState() => _TasksViewState();
}

class _TasksViewState extends State<TasksView> {
  List<TaskInfo> _tasks = const <TaskInfo>[];
  List<ScheduleInfo> _schedules = const <ScheduleInfo>[];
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
      final tasks = await widget.client.tasks();
      final schedules = await widget.client.schedules();
      if (!mounted) return;
      setState(() {
        _tasks = tasks;
        _schedules = schedules;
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

  Future<void> _newTask() async {
    final text = await _promptText('新任务', '要它做什么？');
    if (text == null || text.isEmpty) return;
    try {
      await widget.client.addTask(text);
      await _refresh();
    } catch (error) {
      _toast('投递失败：$error');
    }
  }

  Future<void> _newSchedule() async {
    final title = await _promptText('新日程', '标题');
    if (title == null || title.isEmpty) return;
    final prompt = await _promptText('新日程', '到点要它做什么？');
    if (prompt == null || prompt.isEmpty) return;
    try {
      await widget.client.addSchedule(
        title: title,
        prompt: prompt,
        cron: '0 8 * * *',
      );
      await _refresh();
    } catch (error) {
      _toast('日程没建成：$error');
    }
  }

  Future<String?> _promptText(String title, String hint) {
    final controller = TextEditingController();
    return showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(title),
        content: TextField(
          controller: controller,
          autofocus: true,
          decoration: InputDecoration(hintText: hint),
        ),
        actions: <Widget>[
          TextButton(
            onPressed: () => Navigator.of(context).pop(),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(controller.text.trim()),
            child: const Text('确定'),
          ),
        ],
      ),
    );
  }

  void _toast(String message) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(message)));
  }

  Color _statusColor(String status) {
    switch (status) {
      case 'done':
        return Colors.green;
      case 'failed':
        return Colors.red;
      case 'cancelled':
        return Colors.grey;
      case 'running':
        return Colors.blue;
      default:
        return Colors.orange;
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: RefreshIndicator(
        onRefresh: _refresh,
        child: _loading
            ? const Center(child: CircularProgressIndicator())
            : ListView(
                padding: const EdgeInsets.all(12),
                children: <Widget>[
                  if (_error != null)
                    ListTile(
                      leading: const Icon(Icons.error_outline),
                      title: Text('读不到任务：$_error'),
                    ),
                  Row(
                    children: <Widget>[
                      const Text('任务'),
                      const Spacer(),
                      TextButton.icon(
                        onPressed: _newTask,
                        icon: const Icon(Icons.add),
                        label: const Text('投递'),
                      ),
                    ],
                  ),
                  if (_tasks.isEmpty) const ListTile(title: Text('还没有任务')),
                  for (final task in _tasks)
                    ListTile(
                      leading: CircleAvatar(
                        radius: 6,
                        backgroundColor: _statusColor(task.status),
                      ),
                      title: Text(task.prompt, maxLines: 2),
                      subtitle: Text(
                        '${task.status} · 第 ${task.attempts} 次'
                        '${task.result.isEmpty ? '' : ' · ${task.result}'}',
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                      ),
                      trailing: task.status == 'queued' || task.status == 'running'
                          ? IconButton(
                              icon: const Icon(Icons.cancel_outlined),
                              onPressed: () async {
                                await widget.client.cancelTask(task.id);
                                await _refresh();
                              },
                            )
                          : null,
                    ),
                  const Divider(height: 32),
                  Row(
                    children: <Widget>[
                      const Text('日程'),
                      const Spacer(),
                      TextButton.icon(
                        onPressed: _newSchedule,
                        icon: const Icon(Icons.schedule),
                        label: const Text('每天 8 点'),
                      ),
                    ],
                  ),
                  if (_schedules.isEmpty) const ListTile(title: Text('还没有日程')),
                  for (final schedule in _schedules)
                    ListTile(
                      title: Text(schedule.title),
                      subtitle: Text('${schedule.cron} · 下次 ${schedule.nextRunAt}'),
                    ),
                ],
              ),
      ),
    );
  }
}
