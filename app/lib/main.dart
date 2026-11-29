import 'package:flutter/material.dart';

import 'rana/ui/rana_app.dart';

/// 新的入口：不再需要登录态和 ProviderScope，服务地址存在本地设置里。
///
/// 旧界面（`app.dart` + `features/*`）保留在仓库里作为对照，但不再被 main 引用。
Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const RanaApp());
}
