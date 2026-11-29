import 'package:flutter_test/flutter_test.dart';
import 'package:personal_agent/rana/ui/rana_app.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  testWidgets('RanaApp 启动不抛异常', (tester) async {
    SharedPreferences.setMockInitialValues(<String, Object>{});
    await tester.pumpWidget(const RanaApp());
    // 首帧是加载态，等 bootstrap 完成
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));
    expect(tester.takeException(), isNull);
    expect(find.byType(RanaApp), findsOneWidget);
  });
}
