/// 轻量存储：只保存服务地址。v1 不做登录，所以没有 token 需要保管。
library;

import 'package:shared_preferences/shared_preferences.dart';

class RanaSettings {
  RanaSettings._();

  static const _baseUrlKey = 'rana.baseUrl';
  static const defaultBaseUrl = 'http://10.0.2.2:8088';

  static Future<String> loadBaseUrl() async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.getString(_baseUrlKey) ?? defaultBaseUrl;
  }

  static Future<void> saveBaseUrl(String value) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_baseUrlKey, value.trim());
  }
}
