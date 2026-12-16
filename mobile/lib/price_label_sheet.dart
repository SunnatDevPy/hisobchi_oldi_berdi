import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'api_client.dart';
import 'barcode_scanner_dialog.dart';

const String _kLocalCatalogKey = 'hisobchi_local_yespos_catalog_v1';
const String _kLocalCatalogSyncedKey = 'hisobchi_local_yespos_synced_at_v1';
const String _kPrintFontKey = 'hisobchi_print_font_v1';

const List<Map<String, String>> _kLabelFonts = [
  {'id': 'sans', 'name': 'Standart'},
  {'id': 'condensed', 'name': 'Tor / Yirik'},
  {'id': 'roboto', 'name': 'Zamonaviy'},
  {'id': 'serif', 'name': 'Klassik'},
  {'id': 'mono', 'name': 'Kassa'},
  {'id': 'italic', 'name': 'Qiyshiq'},
];

String _normSearch(String s) {
  const cyr = {
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'yo',
    'ж': 'j', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm',
    'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
    'ф': 'f', 'х': 'x', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'sh', 'ъ': '',
    'ы': 'i', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya', 'ў': 'o', 'қ': 'q',
    'ғ': 'g', 'ҳ': 'h', '’': "'", '‘': "'", '`': "'",
  };
  final low = s.toLowerCase().trim();
  final buf = StringBuffer();
  for (var i = 0; i < low.length; i++) {
    final ch = low[i];
    buf.write(cyr[ch] ?? ch);
  }
  return buf.toString();
}

class PriceLabelPrintSheet extends StatefulWidget {
  final HisobchiApiClient api;
  final void Function(String, {bool isError}) showSnack;

  const PriceLabelPrintSheet({
    super.key,
    required this.api,
    required this.showSnack,
  });

  @override
  State<PriceLabelPrintSheet> createState() => _PriceLabelPrintSheetState();
}

class _PrintQueueItem {
  final String name;
  final double price;
  final String barcode;
  final String sku;
  int qty;

  _PrintQueueItem({
    required this.name,
    required this.price,
    this.barcode = '',
    this.sku = '',
    this.qty = 1,
  });

  Map<String, dynamic> toJson() => {
        'name': name,
        'price': price,
        'barcode': barcode,
        'sku': sku,
        'qty': qty,
      };
}

class _PriceLabelPrintSheetState extends State<PriceLabelPrintSheet> {
  final _searchCtrl = TextEditingController();
  final _customWCtrl = TextEditingController(text: '58');
  final _customHCtrl = TextEditingController(text: '40');
  Timer? _searchDebounce;
  Timer? _pollTimer;

  bool _loading = true;
  bool _sending = false;
  bool _syncingCatalog = false;

  List<Map<String, dynamic>> _stations = const [];
  List<Map<String, dynamic>> _templates = const [];
  List<Map<String, dynamic>> _jobs = const [];
  List<Map<String, dynamic>> _allCatalog = const [];
  List<Map<String, dynamic>> _products = const [];
  String _catalogSyncedAt = '';

  int? _selectedStationId;
  String _selectedPrinter = '';
  String _templateSlug = '58x40';
  String _fontFamily = 'sans';
  int _customRotation = 0;

  final List<_PrintQueueItem> _queue = [];
  Uint8List? _previewPng;
  bool _previewLoading = false;

  @override
  void initState() {
    super.initState();
    _loadInitial();
    _pollTimer = Timer.periodic(const Duration(seconds: 5), (_) {
      if (mounted) _refreshStationsAndJobs();
    });
  }

  @override
  void dispose() {
    _searchDebounce?.cancel();
    _pollTimer?.cancel();
    _searchCtrl.dispose();
    _customWCtrl.dispose();
    _customHCtrl.dispose();
    super.dispose();
  }

  Map<String, dynamic>? get _activeStation {
    if (_selectedStationId == null) return null;
    for (final s in _stations) {
      if ((s['id'] as num?)?.toInt() == _selectedStationId) return s;
    }
    return null;
  }

  Future<void> _loadLocalCatalogFromPhone() async {
    final prefs = await SharedPreferences.getInstance();
    final savedFont = (prefs.getString(_kPrintFontKey) ?? '').trim();
    if (_kLabelFonts.any((f) => f['id'] == savedFont)) {
      _fontFamily = savedFont;
    }
    final raw = prefs.getString(_kLocalCatalogKey);
    final synced = prefs.getString(_kLocalCatalogSyncedKey) ?? '';
    if (raw != null && raw.isNotEmpty) {
      try {
        final decoded = jsonDecode(raw);
        if (decoded is List) {
          final items = decoded.whereType<Map<String, dynamic>>().toList();
          _allCatalog = items;
          _catalogSyncedAt = synced;
          _products = _filterLocalCatalog(_searchCtrl.text);
          return;
        }
      } catch (_) {}
    }
    _allCatalog = const [];
    _catalogSyncedAt = '';
    _products = const [];
  }

  Future<void> _syncCatalogToPhone({bool forceServerRefresh = true, bool silent = false}) async {
    if (_syncingCatalog) return;
    if (mounted) setState(() => _syncingCatalog = true);
    try {
      final data = await widget.api.getYesposCatalogDump(refresh: forceServerRefresh);
      final items = ((data['items'] as List?) ?? const [])
          .whereType<Map<String, dynamic>>()
          .toList();
      final now = DateTime.now();
      final stamp =
          '${now.day.toString().padLeft(2, '0')}.${now.month.toString().padLeft(2, '0')} '
          '${now.hour.toString().padLeft(2, '0')}:${now.minute.toString().padLeft(2, '0')}';
      final syncedAt = (data['synced_at'] ?? '').toString().trim().isNotEmpty
          ? (data['synced_at'] ?? '').toString().trim()
          : stamp;

      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_kLocalCatalogKey, jsonEncode(items));
      await prefs.setString(_kLocalCatalogSyncedKey, syncedAt);

      if (!mounted) return;
      setState(() {
        _allCatalog = items;
        _catalogSyncedAt = syncedAt;
        _products = _filterLocalCatalog(_searchCtrl.text);
        _syncingCatalog = false;
      });
      if (!silent) {
        widget.showSnack('✅ ${items.length} ta mahsulot telefon xotirasiga saqlandi!');
      }
    } catch (e) {
      if (!mounted) return;
      setState(() => _syncingCatalog = false);
      if (!silent) {
        widget.showSnack('Yangilashda xato: $e', isError: true);
      }
    }
  }

  List<Map<String, dynamic>> _filterLocalCatalog(String rawQuery) {
    final q = rawQuery.trim();
    if (q.isEmpty) {
      return _allCatalog.take(40).toList();
    }
    final qLow = q.toLowerCase();
    final qNorm = _normSearch(q);
    final qDigits = q.replaceAll(RegExp(r'\D'), '');
    // Smart scale EAN-13 barcode (e.g. 2100026005304 -> PLU 0026 / 26)
    String? scalePlu4;
    String? scalePluTrim;
    if (qDigits.length == 13 && (qDigits.startsWith('20') || qDigits.startsWith('21') || qDigits.startsWith('22'))) {
      scalePlu4 = qDigits.substring(3, 7);
      scalePluTrim = scalePlu4.replaceFirst(RegExp(r'^0+'), '');
    }

    final exactMatches = <Map<String, dynamic>>[];
    final partialMatches = <Map<String, dynamic>>[];

    for (final p in _allCatalog) {
      final sku = (p['sku'] ?? '').toString().trim().toLowerCase();
      final bc = (p['barcode'] ?? '').toString().trim().toLowerCase();
      final bcs = ((p['barcodes'] as List?) ?? const [])
          .map((e) => e.toString().trim().toLowerCase())
          .toList();
      final allCodes = <String>[if (bc.isNotEmpty) bc, if (sku.isNotEmpty) sku, ...bcs];

      // 1. Exact barcode / SKU / scale PLU match goes straight to the top
      final isExact = allCodes.any((c) =>
          c == qLow ||
          (qDigits.isNotEmpty && c == qDigits) ||
          (scalePlu4 != null && (c == scalePlu4 || c == scalePluTrim)));
      if (isExact) {
        exactMatches.add(p);
        continue;
      }

      // 2. Partial barcode / SKU / name match (Latin & Cyrillic)
      if (allCodes.any((c) => c.contains(qLow))) {
        partialMatches.add(p);
        continue;
      }
      final name = (p['name'] ?? '').toString();
      if (name.toLowerCase().contains(qLow) || _normSearch(name).contains(qNorm)) {
        partialMatches.add(p);
      }
    }

    return [...exactMatches, ...partialMatches].take(40).toList();
  }

  Future<void> _openBarcodeScanner() async {
    final scanned = await Navigator.of(context).push<String>(
      MaterialPageRoute(
        fullscreenDialog: true,
        builder: (_) => const BarcodeScannerDialog(),
      ),
    );
    if (!mounted || scanned == null || scanned.trim().isEmpty) return;
    final code = scanned.trim();
    _searchCtrl.text = code;
    final found = _filterLocalCatalog(code);
    setState(() => _products = found);
    if (found.isEmpty) {
      widget.showSnack('Shtrix-kod ($code) bo‘yicha mahsulot topilmadi', isError: true);
    } else if (found.length == 1) {
      _addProductToQueue(found.first);
      widget.showSnack('✅ Topildi va qo‘shildi: ${found.first['name']}');
    } else {
      widget.showSnack('🔎 ${found.length} ta mahsulot topildi ($code)');
    }
  }

  Future<void> _loadInitial() async {
    setState(() => _loading = true);
    try {
      await _loadLocalCatalogFromPhone();
      final results = await Future.wait([
        widget.api.getPrintStations(),
        widget.api.getPrintTemplates(),
        widget.api.getPrintJobs(limit: 12),
      ]);
      if (!mounted) return;
      final stations = results[0];
      final templates = results[1];
      final jobs = results[2];

      int? stId = _selectedStationId;
      String printer = _selectedPrinter;
      if (stId == null && stations.isNotEmpty) {
        final onlineSt = stations.firstWhere(
          (s) => s['online'] == true,
          orElse: () => stations.first,
        );
        stId = (onlineSt['id'] as num?)?.toInt();
        printer = (onlineSt['selected_printer'] ?? '').toString();
      }

      setState(() {
        _stations = stations;
        _templates = templates;
        _jobs = jobs;
        _selectedStationId = stId;
        _selectedPrinter = printer;
        _loading = false;
      });
      // First time ever when phone local DB is empty: populate once quietly
      if (_allCatalog.isEmpty) {
        await _syncCatalogToPhone(forceServerRefresh: false, silent: true);
      }
      _refreshPreview();
    } catch (e) {
      if (!mounted) return;
      setState(() => _loading = false);
      widget.showSnack('Yuklashda xato: $e', isError: true);
    }
  }

  Future<void> _refreshStationsAndJobs() async {
    try {
      final results = await Future.wait([
        widget.api.getPrintStations(),
        widget.api.getPrintJobs(limit: 12),
      ]);
      if (!mounted) return;
      final stations = results[0];
      final jobs = results[1];
      int? stId = _selectedStationId;
      String printer = _selectedPrinter;
      if (stId == null && stations.isNotEmpty) {
        stId = (stations.first['id'] as num?)?.toInt();
        printer = (stations.first['selected_printer'] ?? '').toString();
      } else if (stId != null) {
        for (final s in stations) {
          if ((s['id'] as num?)?.toInt() == stId && printer.isEmpty) {
            printer = (s['selected_printer'] ?? '').toString();
          }
        }
      }
      setState(() {
        _stations = stations;
        _jobs = jobs;
        _selectedStationId = stId;
        _selectedPrinter = printer;
      });
    } catch (_) {
      // silent background poll
    }
  }

  void _onSearchChanged(String q) {
    _searchDebounce?.cancel();
    _searchDebounce = Timer(const Duration(milliseconds: 80), () {
      if (!mounted) return;
      setState(() {
        _products = _filterLocalCatalog(q);
      });
    });
  }

  Future<void> _refreshPreview() async {
    final sample = _queue.isNotEmpty
        ? _queue.last
        : (_products.isNotEmpty
            ? _productToItem(_products.first)
            : _PrintQueueItem(
                name: 'Tovuq qazi | Казы из курицы',
                price: 97000,
                barcode: '2100026000001',
                sku: '10029',
              ));
    final isCustom = _templateSlug == 'custom';
    final wMm = isCustom ? double.tryParse(_customWCtrl.text.trim()) : null;
    final hMm = isCustom ? double.tryParse(_customHCtrl.text.trim()) : null;
    setState(() => _previewLoading = true);
    try {
      final png = await widget.api.fetchLabelPreviewPng(
        name: sample.name,
        price: sample.price,
        barcode: sample.barcode,
        sku: sample.sku,
        templateSlug: _templateSlug,
        widthMm: wMm,
        heightMm: hMm,
        rotation: isCustom ? _customRotation : null,
        config: {'font_family': _fontFamily},
      );
      if (!mounted) return;
      setState(() {
        _previewPng = png;
        _previewLoading = false;
      });
    } catch (_) {
      if (mounted) setState(() => _previewLoading = false);
    }
  }

  _PrintQueueItem _productToItem(Map<String, dynamic> p) {
    final name = (p['name'] ?? p['title'] ?? 'Mahsulot').toString().trim();
    final price = ((p['price'] ?? p['sale_price'] ?? 0) as num?)?.toDouble() ?? 0.0;
    final sku = (p['sku'] ?? p['artikul'] ?? p['code'] ?? '').toString().trim();
    String barcode = (p['barcode'] ?? '').toString().trim();
    if (barcode.isEmpty && p['barcodes'] is List && (p['barcodes'] as List).isNotEmpty) {
      barcode = (p['barcodes'] as List).first.toString().trim();
    }
    if (barcode.isEmpty) barcode = sku;
    return _PrintQueueItem(name: name, price: price, barcode: barcode, sku: sku, qty: 1);
  }

  void _addProductToQueue(Map<String, dynamic> p, {int addQty = 1}) {
    final item = _productToItem(p);
    final qty = addQty.clamp(1, 500);
    setState(() {
      final existingIdx = _queue.indexWhere(
        (x) => x.name == item.name && x.sku == item.sku && x.price == item.price,
      );
      if (existingIdx >= 0) {
        _queue[existingIdx].qty = (_queue[existingIdx].qty + qty).clamp(1, 500);
      } else {
        item.qty = qty;
        _queue.add(item);
      }
    });
    _refreshPreview();
  }

  Future<void> _selectFontFamily(String fontId) async {
    if (_fontFamily == fontId) return;
    setState(() => _fontFamily = fontId);
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_kPrintFontKey, fontId);
    } catch (_) {}
    _refreshPreview();
  }

  Future<int?> _showQuantityInputDialog({
    required String title,
    required String subtitle,
    required int initialQty,
  }) async {
    final ctrl = TextEditingController(text: '$initialQty');
    ctrl.selection = TextSelection(baseOffset: 0, extentOffset: ctrl.text.length);
    final result = await showDialog<int>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title, style: const TextStyle(fontSize: 16.5, fontWeight: FontWeight.w800)),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              subtitle,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 12.5, color: Colors.grey),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: ctrl,
              autofocus: true,
              keyboardType: TextInputType.number,
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w900),
              inputFormatters: [FilteringTextInputFormatter.digitsOnly],
              decoration: const InputDecoration(
                labelText: 'Nechta etiketka (1–500)',
                border: OutlineInputBorder(),
                isDense: true,
              ),
              onSubmitted: (v) {
                final parsed = int.tryParse(v.trim());
                if (parsed != null && parsed >= 1) {
                  Navigator.pop(ctx, parsed.clamp(1, 500));
                }
              },
            ),
            const SizedBox(height: 10),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              alignment: WrapAlignment.center,
              children: [
                for (final preset in const [1, 5, 10, 20, 50, 100])
                  ActionChip(
                    label: Text('$preset ta', style: const TextStyle(fontWeight: FontWeight.w700)),
                    onPressed: () => Navigator.pop(ctx, preset),
                  ),
              ],
            ),
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Bekor')),
          FilledButton(
            onPressed: () {
              final parsed = int.tryParse(ctrl.text.trim()) ?? initialQty;
              Navigator.pop(ctx, parsed.clamp(1, 500));
            },
            child: const Text('Saqlash'),
          ),
        ],
      ),
    );
    return result;
  }

  Future<void> _editQueueItemQty(int idx) async {
    if (idx < 0 || idx >= _queue.length) return;
    final item = _queue[idx];
    final picked = await _showQuantityInputDialog(
      title: '🔢 Etiketka sonini kiritish',
      subtitle: item.name,
      initialQty: item.qty,
    );
    if (picked == null || !mounted) return;
    setState(() => _queue[idx].qty = picked);
  }

  Future<void> _addCatalogProductWithQty(Map<String, dynamic> p) async {
    final name = (p['name'] ?? p['title'] ?? 'Mahsulot').toString().trim();
    final picked = await _showQuantityInputDialog(
      title: '🔢 Nechta chop etilsin?',
      subtitle: name,
      initialQty: 1,
    );
    if (picked == null || !mounted) return;
    _addProductToQueue(p, addQty: picked);
  }

  Future<void> _showManualItemDialog() async {
    final nameCtrl = TextEditingController();
    final priceCtrl = TextEditingController();
    final bcCtrl = TextEditingController();
    final skuCtrl = TextEditingController();
    final qtyCtrl = TextEditingController(text: '1');
    final added = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text("Qo'lda mahsulot qo'shish"),
        content: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TextField(
                controller: nameCtrl,
                decoration: const InputDecoration(labelText: 'Mahsulot nomi'),
              ),
              TextField(
                controller: priceCtrl,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(labelText: "Narxi (so'm)"),
              ),
              TextField(
                controller: bcCtrl,
                decoration: const InputDecoration(labelText: 'Shtrix-kod (Barcode)'),
              ),
              TextField(
                controller: skuCtrl,
                decoration: const InputDecoration(labelText: 'Artikul (SKU)'),
              ),
              TextField(
                controller: qtyCtrl,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(labelText: 'Soni (nechta etiketka)'),
              ),
            ],
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Bekor')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text("Qo'shish")),
        ],
      ),
    );
    if (added == true && nameCtrl.text.trim().isNotEmpty) {
      setState(() {
        _queue.add(
          _PrintQueueItem(
            name: nameCtrl.text.trim(),
            price: double.tryParse(priceCtrl.text.replaceAll(' ', '').trim()) ?? 0,
            barcode: bcCtrl.text.trim(),
            sku: skuCtrl.text.trim(),
            qty: (int.tryParse(qtyCtrl.text.trim()) ?? 1).clamp(1, 500),
          ),
        );
      });
      _refreshPreview();
    }
  }

  Future<void> _generatePairCodeDialog() async {
    final nameCtrl = TextEditingController(text: 'Kassa PC');
    final go = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('🖥 Yangi kompyuter ulash'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              "Kompyuterga nom bering (masalan: Kassa 1 PC). Keyin chiqadigan 6 xonali kodni Windows Print Agent dasturiga kiriting.",
              style: TextStyle(fontSize: 13),
            ),
            const SizedBox(height: 10),
            TextField(
              controller: nameCtrl,
              decoration: const InputDecoration(
                labelText: 'Kompyuter nomi',
                border: OutlineInputBorder(),
              ),
            ),
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Bekor')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Kod olish')),
        ],
      ),
    );
    if (go != true) return;
    try {
      final res = await widget.api.createPrintPairCode(stationName: nameCtrl.text.trim());
      if (!mounted) return;
      final code = (res['code'] ?? '').toString();
      await showDialog<void>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('🔗 6 xonali ulash kodi'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Text(
                'Windows kompyuterdagi HisobchiPrintAgent dasturiga shu kodni yozing:',
                style: TextStyle(fontSize: 13),
              ),
              const SizedBox(height: 14),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 12),
                decoration: BoxDecoration(
                  color: Theme.of(ctx).colorScheme.primaryContainer,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: SelectableText(
                  code,
                  style: const TextStyle(
                    fontSize: 32,
                    fontWeight: FontWeight.w900,
                    letterSpacing: 6,
                  ),
                ),
              ),
              const SizedBox(height: 10),
              const Text(
                'Kod 15 daqiqa amal qiladi. Ulangandan so‘ng printer ro‘yxati avtomatik chiqadi.',
                style: TextStyle(fontSize: 12, color: Colors.grey),
                textAlign: TextAlign.center,
              ),
            ],
          ),
          actions: [
            TextButton.icon(
              onPressed: () async {
                await Clipboard.setData(ClipboardData(text: code));
                widget.showSnack('Kod nusxalandi: $code');
              },
              icon: const Icon(Icons.copy_rounded, size: 18),
              label: const Text('Nusxalash'),
            ),
            FilledButton(
              onPressed: () {
                Navigator.pop(ctx);
                _refreshStationsAndJobs();
              },
              child: const Text('Tayyor'),
            ),
          ],
        ),
      );
    } catch (e) {
      widget.showSnack('Kod yaratishda xato: $e', isError: true);
    }
  }

  Map<String, dynamic>? get _activeTemplate {
    for (final t in _templates) {
      if (t['slug'] == _templateSlug) return t;
    }
    return null;
  }

  Future<void> _openTemplateEditor({Map<String, dynamic>? existing}) async {
    final saved = await showModalBottomSheet<Map<String, dynamic>>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (ctx) => _LabelTemplateEditorSheet(
        api: widget.api,
        existing: existing,
        showSnack: widget.showSnack,
      ),
    );
    if (saved == null || !mounted) return;
    try {
      final tpls = await widget.api.getPrintTemplates();
      if (!mounted) return;
      final savedCfg = saved['config'];
      final savedFont = (savedCfg is Map ? savedCfg['font_family'] : null)?.toString().trim() ?? '';
      setState(() {
        _templates = tpls;
        _templateSlug = (saved['slug'] ?? _templateSlug).toString();
        if (_kLabelFonts.any((f) => f['id'] == savedFont)) {
          _fontFamily = savedFont;
        }
      });
      _refreshPreview();
    } catch (_) {}
  }

  Future<void> _deleteCustomTemplate(Map<String, dynamic> tpl) async {
    final id = (tpl['id'] as num?)?.toInt();
    if (id == null) return;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text("Shablonni o'chirish"),
        content: Text("«${tpl['name']}» shablonini o'chirishni tasdiqlaysizmi?"),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Bekor')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text("O'chirish")),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await widget.api.deletePrintTemplate(id);
      final tpls = await widget.api.getPrintTemplates();
      if (!mounted) return;
      setState(() {
        _templates = tpls;
        _templateSlug = '58x40';
      });
      widget.showSnack("Shablon o'chirildi");
      _refreshPreview();
    } catch (e) {
      widget.showSnack('$e', isError: true);
    }
  }

  Future<void> _sendPrintJob() async {
    final stId = _selectedStationId;
    if (stId == null) {
      widget.showSnack('Avval Windows kompyuterni ulang (+ Yangi kompyuter)', isError: true);
      return;
    }
    if (_queue.isEmpty) {
      widget.showSnack('Chop etish uchun kamida 1 ta mahsulot tanlang', isError: true);
      return;
    }
    final isCustom = _templateSlug == 'custom';
    final wMm = isCustom ? double.tryParse(_customWCtrl.text.trim()) : null;
    final hMm = isCustom ? double.tryParse(_customHCtrl.text.trim()) : null;
    if (isCustom && (wMm == null || hMm == null || wMm < 20 || hMm < 15)) {
      widget.showSnack("O'lcham noto'g'ri (kamida 20×15 mm)", isError: true);
      return;
    }

    setState(() => _sending = true);
    try {
      final res = await widget.api.createPrintJob(
        stationId: stId,
        printerName: _selectedPrinter,
        templateSlug: _templateSlug,
        widthMm: wMm,
        heightMm: hMm,
        rotation: isCustom ? _customRotation : null,
        config: {'font_family': _fontFamily},
        items: _queue.map((e) => e.toJson()).toList(),
      );
      if (!mounted) return;
      widget.showSnack((res['message'] ?? '🖨 Chop etishga yuborildi!').toString());
      setState(() {
        _sending = false;
        _queue.clear();
      });
      await _refreshStationsAndJobs();
    } catch (e) {
      if (!mounted) return;
      setState(() => _sending = false);
      widget.showSnack('Chop etishda xato: $e', isError: true);
    }
  }

  String _fmtSum(num val) {
    final s = val.round().toString();
    final buf = StringBuffer();
    for (var i = 0; i < s.length; i++) {
      if (i > 0 && (s.length - i) % 3 == 0) buf.write(' ');
      buf.write(s[i]);
    }
    return buf.toString();
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final st = _activeStation;
    final printers = ((st?['printers'] as List?) ?? const [])
        .map((e) => e.toString())
        .where((e) => e.isNotEmpty)
        .toList();
    final totalLabels = _queue.fold<int>(0, (acc, x) => acc + x.qty);

    return DraggableScrollableSheet(
      initialChildSize: 0.94,
      minChildSize: 0.6,
      maxChildSize: 0.98,
      expand: false,
      builder: (ctx, scrollCtrl) => Material(
        color: cs.surface,
        borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
        child: Column(
          children: [
            // Header
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 12, 8, 8),
              child: Row(
                children: [
                  const Icon(Icons.print_rounded, size: 24),
                  const SizedBox(width: 8),
                  const Expanded(
                    child: Text(
                      'Cennik / Etiketka (XP-365B)',
                      style: TextStyle(fontSize: 17, fontWeight: FontWeight.w800),
                    ),
                  ),
                  TextButton.icon(
                    onPressed: _generatePairCodeDialog,
                    icon: const Icon(Icons.add_link_rounded, size: 18),
                    label: const Text('Komp ulash'),
                  ),
                  IconButton(
                    icon: const Icon(Icons.close_rounded),
                    onPressed: () => Navigator.pop(context),
                  ),
                ],
              ),
            ),
            const Divider(height: 1),
            Expanded(
              child: _loading
                  ? const Center(child: CircularProgressIndicator())
                  : ListView(
                      controller: scrollCtrl,
                      padding: const EdgeInsets.all(14),
                      children: [
                        // 1. Station & USB Printer card
                        Card(
                          child: Padding(
                            padding: const EdgeInsets.all(12),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.stretch,
                              children: [
                                Row(
                                  children: [
                                    Icon(
                                      st?['online'] == true
                                          ? Icons.circle
                                          : Icons.circle_outlined,
                                      size: 12,
                                      color: st?['online'] == true
                                          ? Colors.green
                                          : Colors.redAccent,
                                    ),
                                    const SizedBox(width: 6),
                                    Expanded(
                                      child: Text(
                                        _stations.isEmpty
                                            ? 'Hech qaysi kompyuter ulanmagan'
                                            : (st?['online'] == true
                                                ? '${st?['name']} — ONLAYN'
                                                : '${st?['name']} — OFLAYN'),
                                        style: const TextStyle(
                                          fontWeight: FontWeight.w800,
                                          fontSize: 13.5,
                                        ),
                                      ),
                                    ),
                                    IconButton(
                                      tooltip: 'Yangilash',
                                      icon: const Icon(Icons.refresh_rounded, size: 20),
                                      onPressed: _refreshStationsAndJobs,
                                    ),
                                  ],
                                ),
                                if (_stations.isEmpty) ...[
                                  const SizedBox(height: 6),
                                  const Text(
                                    'Windows kompyuterda HisobchiPrintAgent.exe ni ishga tushiring va tepadan "Komp ulash" orqali 6 xonali kod oling.',
                                    style: TextStyle(fontSize: 12.5, color: Colors.grey),
                                  ),
                                ] else ...[
                                  if (_stations.length > 1) ...[
                                    const SizedBox(height: 8),
                                    DropdownButtonFormField<int>(
                                      value: _selectedStationId,
                                      decoration: const InputDecoration(
                                        labelText: 'Kompyuter',
                                        isDense: true,
                                        border: OutlineInputBorder(),
                                      ),
                                      items: _stations
                                          .map(
                                            (s) => DropdownMenuItem<int>(
                                              value: (s['id'] as num).toInt(),
                                              child: Text(
                                                '${s['online'] == true ? '🟢' : '🔴'} ${s['name']}',
                                              ),
                                            ),
                                          )
                                          .toList(),
                                      onChanged: (v) {
                                        if (v == null) return;
                                        final picked = _stations.firstWhere(
                                          (s) => (s['id'] as num).toInt() == v,
                                        );
                                        setState(() {
                                          _selectedStationId = v;
                                          _selectedPrinter =
                                              (picked['selected_printer'] ?? '').toString();
                                        });
                                      },
                                    ),
                                  ],
                                  if (printers.isNotEmpty) ...[
                                    const SizedBox(height: 8),
                                    DropdownButtonFormField<String>(
                                      value: printers.contains(_selectedPrinter)
                                          ? _selectedPrinter
                                          : printers.first,
                                      decoration: const InputDecoration(
                                        labelText: 'USB Printer',
                                        isDense: true,
                                        border: OutlineInputBorder(),
                                      ),
                                      items: printers
                                          .map(
                                            (p) => DropdownMenuItem<String>(
                                              value: p,
                                              child: Text(p, overflow: TextOverflow.ellipsis),
                                            ),
                                          )
                                          .toList(),
                                      onChanged: (v) async {
                                        if (v == null || _selectedStationId == null) return;
                                        setState(() => _selectedPrinter = v);
                                        try {
                                          await widget.api.updatePrintStation(
                                            _selectedStationId!,
                                            selectedPrinter: v,
                                          );
                                          widget.showSnack('USB printer saqlandi: $v');
                                        } catch (e) {
                                          widget.showSnack('$e', isError: true);
                                        }
                                      },
                                    ),
                                  ],
                                ],
                              ],
                            ),
                          ),
                        ),
                        const SizedBox(height: 10),

                        // 2. OkaPOS Label Template & Size Picker + Custom Creator + Live Preview
                        Card(
                          child: Padding(
                            padding: const EdgeInsets.all(12),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Row(
                                  children: [
                                    const Expanded(
                                      child: Text(
                                        '📐 Etiketka dizayni (OkaPOS + Shaxsiy)',
                                        style: TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5),
                                      ),
                                    ),
                                    TextButton.icon(
                                      onPressed: () => _openTemplateEditor(),
                                      icon: const Icon(Icons.add_rounded, size: 18),
                                      label: const Text('Yangi shablon'),
                                    ),
                                  ],
                                ),
                                const SizedBox(height: 6),
                                Wrap(
                                  spacing: 6,
                                  runSpacing: 6,
                                  children: [
                                    for (final t in _templates)
                                      ChoiceChip(
                                        label: Text(
                                          '${t['is_custom'] == true ? '✨ ' : ''}${t['name'] ?? t['slug']}',
                                        ),
                                        selected: _templateSlug == t['slug'],
                                        onSelected: (_) {
                                          final cfg = t['config'];
                                          final tplFont = (t['is_custom'] == true && cfg is Map)
                                              ? (cfg['font_family'] ?? '').toString().trim()
                                              : '';
                                          setState(() {
                                            _templateSlug = t['slug'].toString();
                                            if (_kLabelFonts.any((f) => f['id'] == tplFont)) {
                                              _fontFamily = tplFont;
                                            }
                                          });
                                          _refreshPreview();
                                        },
                                      ),
                                    ChoiceChip(
                                      label: const Text('Erkin mm'),
                                      selected: _templateSlug == 'custom',
                                      onSelected: (_) {
                                        setState(() => _templateSlug = 'custom');
                                        _refreshPreview();
                                      },
                                    ),
                                  ],
                                ),
                                const SizedBox(height: 8),
                                const Text(
                                  '🔤 Shrift turi',
                                  style: TextStyle(fontWeight: FontWeight.w700, fontSize: 12.5),
                                ),
                                const SizedBox(height: 4),
                                Wrap(
                                  spacing: 6,
                                  runSpacing: 6,
                                  children: [
                                    for (final f in _kLabelFonts)
                                      ChoiceChip(
                                        label: Text(
                                          f['name']!,
                                          style: const TextStyle(fontSize: 12.5),
                                        ),
                                        selected: _fontFamily == f['id'],
                                        onSelected: (_) => _selectFontFamily(f['id']!),
                                      ),
                                  ],
                                ),
                                if (_activeTemplate?['is_custom'] == true) ...[
                                  const SizedBox(height: 6),
                                  Row(
                                    children: [
                                      TextButton.icon(
                                        onPressed: () => _openTemplateEditor(existing: _activeTemplate),
                                        icon: const Icon(Icons.edit_rounded, size: 16),
                                        label: const Text('Tahrirlash'),
                                      ),
                                      TextButton.icon(
                                        onPressed: () => _deleteCustomTemplate(_activeTemplate!),
                                        icon: const Icon(Icons.delete_outline_rounded, size: 16, color: Colors.redAccent),
                                        label: const Text("O'chirish", style: TextStyle(color: Colors.redAccent)),
                                      ),
                                    ],
                                  ),
                                ],
                                if (_templateSlug == 'custom') ...[
                                  const SizedBox(height: 10),
                                  Row(
                                    children: [
                                      Expanded(
                                        child: TextField(
                                          controller: _customWCtrl,
                                          keyboardType: TextInputType.number,
                                          decoration: const InputDecoration(
                                            labelText: 'Eni (mm)',
                                            isDense: true,
                                            border: OutlineInputBorder(),
                                          ),
                                          onSubmitted: (_) => _refreshPreview(),
                                        ),
                                      ),
                                      const SizedBox(width: 8),
                                      Expanded(
                                        child: TextField(
                                          controller: _customHCtrl,
                                          keyboardType: TextInputType.number,
                                          decoration: const InputDecoration(
                                            labelText: "Bo'yi (mm)",
                                            isDense: true,
                                            border: OutlineInputBorder(),
                                          ),
                                          onSubmitted: (_) => _refreshPreview(),
                                        ),
                                      ),
                                      const SizedBox(width: 8),
                                      FilterChip(
                                        label: const Text('90°'),
                                        selected: _customRotation == 90,
                                        onSelected: (v) {
                                          setState(() => _customRotation = v ? 90 : 0);
                                          _refreshPreview();
                                        },
                                      ),
                                      IconButton(
                                        icon: const Icon(Icons.visibility_rounded),
                                        onPressed: _refreshPreview,
                                      ),
                                    ],
                                  ),
                                ],
                                const SizedBox(height: 10),
                                Center(
                                  child: Container(
                                    constraints: const BoxConstraints(maxHeight: 165, maxWidth: 260),
                                    padding: const EdgeInsets.all(6),
                                    decoration: BoxDecoration(
                                      color: Colors.white,
                                      borderRadius: BorderRadius.circular(8),
                                      border: Border.all(color: Colors.grey.shade400),
                                    ),
                                    child: _previewLoading
                                        ? const SizedBox(
                                            width: 180,
                                            height: 110,
                                            child: Center(child: CircularProgressIndicator()),
                                          )
                                        : (_previewPng != null
                                            ? Image.memory(_previewPng!, fit: BoxFit.contain)
                                            : const SizedBox(
                                                width: 180,
                                                height: 100,
                                                child: Center(child: Text('Preview')),
                                              )),
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ),
                        const SizedBox(height: 10),

                        // 3. Selected Print Queue
                        if (_queue.isNotEmpty) ...[
                          Card(
                            color: cs.primaryContainer.withValues(alpha: 0.35),
                            child: Padding(
                              padding: const EdgeInsets.all(12),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.stretch,
                                children: [
                                  Row(
                                    children: [
                                      Expanded(
                                        child: Text(
                                          '🖨 Tanlanganlar (${_queue.length} xil • $totalLabels dona)',
                                          style: const TextStyle(
                                            fontWeight: FontWeight.w800,
                                            fontSize: 13.5,
                                          ),
                                        ),
                                      ),
                                      TextButton(
                                        onPressed: () => setState(() => _queue.clear()),
                                        child: const Text('Tozalash'),
                                      ),
                                    ],
                                  ),
                                  for (var i = 0; i < _queue.length; i++)
                                    ListTile(
                                      dense: true,
                                      contentPadding: EdgeInsets.zero,
                                      title: Text(
                                        _queue[i].name,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: const TextStyle(fontWeight: FontWeight.w700),
                                      ),
                                      subtitle: Text(
                                        "${_fmtSum(_queue[i].price)} so'm${_queue[i].sku.isNotEmpty ? ' • ${_queue[i].sku}' : ''}",
                                      ),
                                      trailing: Row(
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          IconButton(
                                            icon: const Icon(Icons.remove_circle_outline, size: 20),
                                            onPressed: () {
                                              setState(() {
                                                if (_queue[i].qty > 1) {
                                                  _queue[i].qty -= 1;
                                                } else {
                                                  _queue.removeAt(i);
                                                }
                                              });
                                            },
                                          ),
                                          InkWell(
                                            borderRadius: BorderRadius.circular(8),
                                            onTap: () => _editQueueItemQty(i),
                                            child: Container(
                                              constraints: const BoxConstraints(minWidth: 44),
                                              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                                              decoration: BoxDecoration(
                                                color: cs.surface,
                                                borderRadius: BorderRadius.circular(8),
                                                border: Border.all(color: cs.primary.withValues(alpha: 0.55)),
                                              ),
                                              child: Text(
                                                '${_queue[i].qty}',
                                                textAlign: TextAlign.center,
                                                style: TextStyle(
                                                  fontWeight: FontWeight.w900,
                                                  fontSize: 14,
                                                  color: cs.primary,
                                                ),
                                              ),
                                            ),
                                          ),
                                          IconButton(
                                            icon: const Icon(Icons.add_circle_outline, size: 20),
                                            onPressed: () => setState(() => _queue[i].qty += 1),
                                          ),
                                        ],
                                      ),
                                    ),
                                  const SizedBox(height: 6),
                                  FilledButton.icon(
                                    onPressed: _sending ? null : _sendPrintJob,
                                    icon: _sending
                                        ? const SizedBox(
                                            width: 18,
                                            height: 18,
                                            child: CircularProgressIndicator(strokeWidth: 2),
                                          )
                                        : const Icon(Icons.print_rounded),
                                    label: Text(
                                      _sending
                                          ? 'Yuborilmoqda...'
                                          : '🖨 Chop etish ($totalLabels ta etiketka)',
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),
                          const SizedBox(height: 10),
                        ],

                        // 4. Local Phone YesPOS Catalog Search + Barcode Scanner + Manual Sync
                        Card(
                          child: Padding(
                            padding: const EdgeInsets.all(12),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.stretch,
                              children: [
                                Row(
                                  children: [
                                    Expanded(
                                      child: Column(
                                        crossAxisAlignment: CrossAxisAlignment.start,
                                        children: [
                                          Text(
                                            '📦 Mahsulotlar (${_allCatalog.length} ta)',
                                            style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5),
                                          ),
                                          Text(
                                            _catalogSyncedAt.isNotEmpty
                                                ? 'Telefon bazasida • $_catalogSyncedAt'
                                                : 'Telefon bazasi bo‘sh — Yangilash bosing',
                                            style: const TextStyle(fontSize: 11.5, color: Colors.grey),
                                          ),
                                        ],
                                      ),
                                    ),
                                    TextButton.icon(
                                      onPressed: _syncingCatalog
                                          ? null
                                          : () => _syncCatalogToPhone(forceServerRefresh: true),
                                      icon: _syncingCatalog
                                          ? const SizedBox(
                                              width: 14,
                                              height: 14,
                                              child: CircularProgressIndicator(strokeWidth: 2),
                                            )
                                          : const Icon(Icons.sync_rounded, size: 17),
                                      label: Text(_syncingCatalog ? '...' : 'Yangilash'),
                                    ),
                                    TextButton.icon(
                                      onPressed: _showManualItemDialog,
                                      icon: const Icon(Icons.edit_note_rounded, size: 17),
                                      label: const Text("Qo'lda"),
                                    ),
                                  ],
                                ),
                                const SizedBox(height: 6),
                                Row(
                                  children: [
                                    Expanded(
                                      child: TextField(
                                        controller: _searchCtrl,
                                        onChanged: _onSearchChanged,
                                        decoration: InputDecoration(
                                          hintText: 'Nomi, artikul yoki shtrix-kod...',
                                          prefixIcon: const Icon(Icons.search_rounded),
                                          suffixIcon: _searchCtrl.text.isNotEmpty
                                              ? IconButton(
                                                  icon: const Icon(Icons.clear_rounded),
                                                  onPressed: () {
                                                    _searchCtrl.clear();
                                                    _onSearchChanged('');
                                                  },
                                                )
                                              : null,
                                          isDense: true,
                                          border: const OutlineInputBorder(),
                                        ),
                                      ),
                                    ),
                                    const SizedBox(width: 8),
                                    FilledButton.tonal(
                                      onPressed: _openBarcodeScanner,
                                      style: FilledButton.styleFrom(
                                        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 13),
                                      ),
                                      child: const Icon(Icons.qr_code_scanner_rounded, size: 22),
                                    ),
                                  ],
                                ),
                                const SizedBox(height: 8),
                                if (_products.isEmpty)
                                  Padding(
                                    padding: const EdgeInsets.symmetric(vertical: 16),
                                    child: Text(
                                      _allCatalog.isEmpty
                                          ? 'Mahsulotlarni yuklash uchun tepadan "Yangilash" tugmasini bosing'
                                          : 'Mahsulot topilmadi',
                                      textAlign: TextAlign.center,
                                      style: const TextStyle(color: Colors.grey),
                                    ),
                                  )
                                else
                                  for (final p in _products.take(25))
                                    ListTile(
                                      dense: true,
                                      contentPadding: EdgeInsets.zero,
                                      title: Text(
                                        (p['name'] ?? '').toString(),
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: const TextStyle(fontWeight: FontWeight.w600),
                                      ),
                                      subtitle: Text(
                                        "${_fmtSum(((p['price'] ?? 0) as num?) ?? 0)} so'm"
                                        "${(p['sku'] ?? '').toString().isNotEmpty ? ' • Art: ${p['sku']}' : ''}"
                                        "${(p['barcode'] ?? '').toString().isNotEmpty && p['barcode'] != p['sku'] ? ' • BC: ${p['barcode']}' : ''}",
                                      ),
                                      onTap: () => _addCatalogProductWithQty(p),
                                      trailing: IconButton(
                                        tooltip: '+1 qo‘shish',
                                        icon: const Icon(Icons.add_box_rounded),
                                        color: cs.primary,
                                        onPressed: () => _addProductToQueue(p),
                                      ),
                                    ),
                              ],
                            ),
                          ),
                        ),

                        // 5. Recent Print Jobs Status
                        if (_jobs.isNotEmpty) ...[
                          const SizedBox(height: 10),
                          Card(
                            child: Padding(
                              padding: const EdgeInsets.all(12),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  const Text(
                                    '🕒 Oxirgi chop etish buyruqlari',
                                    style: TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5),
                                  ),
                                  const SizedBox(height: 6),
                                  for (final j in _jobs.take(8))
                                    ListTile(
                                      dense: true,
                                      contentPadding: EdgeInsets.zero,
                                      leading: Text(
                                        j['status'] == 'done'
                                            ? '✅'
                                            : (j['status'] == 'error'
                                                ? '❌'
                                                : (j['status'] == 'printing' ? '🖨' : '⏳')),
                                        style: const TextStyle(fontSize: 18),
                                      ),
                                      title: Text(
                                        "#${j['id']} • ${j['total_labels']} ta (${j['template_slug']}) → ${j['printer_name']}",
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700),
                                      ),
                                      subtitle: Text(
                                        j['status'] == 'error' && (j['error_message'] ?? '').toString().isNotEmpty
                                            ? '${j['error_message']}'
                                            : '${j['station_name']} • ${j['created_at']}',
                                        style: TextStyle(
                                          fontSize: 11.5,
                                          color: j['status'] == 'error' ? Colors.redAccent : Colors.grey,
                                        ),
                                      ),
                                      trailing: j['status'] == 'error'
                                          ? IconButton(
                                              tooltip: 'Qayta urinish',
                                              icon: const Icon(Icons.replay_rounded, size: 18),
                                              onPressed: () async {
                                                await widget.api.retryPrintJob((j['id'] as num).toInt());
                                                _refreshStationsAndJobs();
                                              },
                                            )
                                          : null,
                                    ),
                                ],
                              ),
                            ),
                          ),
                        ],
                        const SizedBox(height: 24),
                      ],
                    ),
            ),
          ],
        ),
      ),
    );
  }
}

class _LabelTemplateEditorSheet extends StatefulWidget {
  final HisobchiApiClient api;
  final Map<String, dynamic>? existing;
  final void Function(String, {bool isError}) showSnack;

  const _LabelTemplateEditorSheet({
    required this.api,
    this.existing,
    required this.showSnack,
  });

  @override
  State<_LabelTemplateEditorSheet> createState() => _LabelTemplateEditorSheetState();
}

class _LabelTemplateEditorSheetState extends State<_LabelTemplateEditorSheet> {
  late final TextEditingController _nameCtrl;
  late final TextEditingController _wCtrl;
  late final TextEditingController _hCtrl;
  late final TextEditingController _gapCtrl;
  late final TextEditingController _headerCtrl;
  late final TextEditingController _currencyCtrl;
  late final TextEditingController _artPrefixCtrl;

  bool _rot90 = false;
  bool _showName = true;
  bool _showPrice = true;
  bool _showCurrency = false;
  bool _showBarcode = true;
  bool _showArticle = true;
  bool _showDate = true;
  bool _showBorder = false;
  String _fontFamily = 'sans';

  double _nameScale = 1.0;
  double _priceScale = 1.0;
  double _offsetX = 0.0;
  double _offsetY = 0.0;

  Uint8List? _previewPng;
  bool _previewBusy = false;
  bool _saving = false;
  Timer? _debounce;

  @override
  void initState() {
    super.initState();
    final ex = widget.existing;
    final cfg = (ex?['config'] is Map<String, dynamic>)
        ? (ex!['config'] as Map<String, dynamic>)
        : <String, dynamic>{};

    _nameCtrl = TextEditingController(text: (ex?['name'] ?? 'Mening cennigim 58×40').toString());
    _wCtrl = TextEditingController(text: ((ex?['width_mm'] as num?) ?? 58).toStringAsFixed(0));
    _hCtrl = TextEditingController(text: ((ex?['height_mm'] as num?) ?? 40).toStringAsFixed(0));
    _gapCtrl = TextEditingController(text: ((ex?['gap_mm'] as num?) ?? 2).toStringAsFixed(0));
    _headerCtrl = TextEditingController(text: (cfg['header_text'] ?? '').toString());
    _currencyCtrl = TextEditingController(text: (cfg['currency_text'] ?? "so'm").toString());
    _artPrefixCtrl = TextEditingController(text: (cfg['article_prefix'] ?? '').toString());

    _rot90 = ((ex?['rotation'] as num?)?.toInt() ?? 0) == 90;
    _showName = cfg['show_name'] != false;
    _showPrice = cfg['show_price'] != false;
    _showCurrency = cfg['show_currency'] == true;
    _showBarcode = cfg['show_barcode'] != false;
    _showArticle = cfg['show_article'] != false;
    _showDate = ex == null ? true : cfg['show_date'] != false;
    _showBorder = cfg['show_border'] == true;
    final exFont = (cfg['font_family'] ?? 'sans').toString().trim();
    _fontFamily = _kLabelFonts.any((f) => f['id'] == exFont) ? exFont : 'sans';
    _nameScale = ((cfg['name_scale'] as num?)?.toDouble() ?? 1.0).clamp(0.6, 1.5);
    _priceScale = ((cfg['price_scale'] as num?)?.toDouble() ?? 1.0).clamp(0.6, 1.5);
    _offsetX = ((cfg['offset_x_mm'] as num?)?.toDouble() ?? 0.0).clamp(-5.0, 5.0);
    _offsetY = ((cfg['offset_y_mm'] as num?)?.toDouble() ?? 0.0).clamp(-5.0, 5.0);

    _refreshPreviewNow();
  }

  @override
  void dispose() {
    _debounce?.cancel();
    _nameCtrl.dispose();
    _wCtrl.dispose();
    _hCtrl.dispose();
    _gapCtrl.dispose();
    _headerCtrl.dispose();
    _currencyCtrl.dispose();
    _artPrefixCtrl.dispose();
    super.dispose();
  }

  Map<String, dynamic> _buildConfig() => {
        'header_text': _headerCtrl.text.trim(),
        'show_name': _showName,
        'show_price': _showPrice,
        'show_currency': _showCurrency,
        'currency_text': _currencyCtrl.text.trim().isEmpty ? "so'm" : _currencyCtrl.text.trim(),
        'show_barcode': _showBarcode,
        'show_article': _showArticle,
        'article_prefix': _artPrefixCtrl.text.trim(),
        'show_date': _showDate,
        'show_border': _showBorder,
        'font_family': _fontFamily,
        'name_scale': double.parse(_nameScale.toStringAsFixed(2)),
        'price_scale': double.parse(_priceScale.toStringAsFixed(2)),
        'offset_x_mm': double.parse(_offsetX.toStringAsFixed(1)),
        'offset_y_mm': double.parse(_offsetY.toStringAsFixed(1)),
      };

  void _schedulePreview() {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 220), _refreshPreviewNow);
  }

  Future<void> _refreshPreviewNow() async {
    final w = (double.tryParse(_wCtrl.text.trim()) ?? 58).clamp(20.0, 100.0);
    final h = (double.tryParse(_hCtrl.text.trim()) ?? 40).clamp(15.0, 120.0);
    setState(() => _previewBusy = true);
    try {
      final png = await widget.api.fetchLabelPreviewPng(
        name: 'Tovuq qazi | Казы из курицы',
        price: 97000,
        barcode: '2100026000001',
        sku: '10029',
        templateSlug: 'custom',
        widthMm: w,
        heightMm: h,
        rotation: _rot90 ? 90 : 0,
        config: _buildConfig(),
      );
      if (!mounted) return;
      setState(() {
        _previewPng = png;
        _previewBusy = false;
      });
    } catch (_) {
      if (mounted) setState(() => _previewBusy = false);
    }
  }

  Future<void> _save() async {
    final name = _nameCtrl.text.trim();
    if (name.isEmpty) {
      widget.showSnack('Shablon nomini kiriting', isError: true);
      return;
    }
    final w = (double.tryParse(_wCtrl.text.trim()) ?? 58).clamp(20.0, 100.0);
    final h = (double.tryParse(_hCtrl.text.trim()) ?? 40).clamp(15.0, 120.0);
    final gap = (double.tryParse(_gapCtrl.text.trim()) ?? 2).clamp(0.0, 10.0);
    setState(() => _saving = true);
    try {
      final exId = (widget.existing?['id'] as num?)?.toInt();
      final res = exId != null
          ? await widget.api.updatePrintTemplate(
              exId,
              name: name,
              widthMm: w,
              heightMm: h,
              rotation: _rot90 ? 90 : 0,
              gapMm: gap,
              config: _buildConfig(),
            )
          : await widget.api.createPrintTemplate(
              name: name,
              widthMm: w,
              heightMm: h,
              rotation: _rot90 ? 90 : 0,
              gapMm: gap,
              config: _buildConfig(),
            );
      if (!mounted) return;
      widget.showSnack('✅ Shablon saqlandi: $name');
      Navigator.pop(context, (res['template'] as Map<String, dynamic>?) ?? <String, dynamic>{});
    } catch (e) {
      if (!mounted) return;
      setState(() => _saving = false);
      widget.showSnack('Saqlashda xato: $e', isError: true);
    }
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return DraggableScrollableSheet(
      initialChildSize: 0.94,
      minChildSize: 0.65,
      maxChildSize: 0.98,
      expand: false,
      builder: (ctx, sc) => Material(
        color: cs.surface,
        borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
        child: Column(
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 12, 8, 8),
              child: Row(
                children: [
                  const Icon(Icons.design_services_rounded),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      widget.existing == null ? '✨ Yangi etiketka shabloni' : '✏️ Shablonni tahrirlash',
                      style: const TextStyle(fontSize: 16.5, fontWeight: FontWeight.w800),
                    ),
                  ),
                  FilledButton.icon(
                    onPressed: _saving ? null : _save,
                    icon: const Icon(Icons.save_rounded, size: 18),
                    label: Text(_saving ? '...' : 'Saqlash'),
                  ),
                  IconButton(
                    icon: const Icon(Icons.close_rounded),
                    onPressed: () => Navigator.pop(context),
                  ),
                ],
              ),
            ),
            const Divider(height: 1),
            // Sticky Live Preview
            Container(
              width: double.infinity,
              color: cs.surfaceContainerHighest.withValues(alpha: 0.4),
              padding: const EdgeInsets.symmetric(vertical: 10),
              child: Center(
                child: Container(
                  constraints: const BoxConstraints(maxHeight: 155, maxWidth: 260),
                  padding: const EdgeInsets.all(6),
                  decoration: BoxDecoration(
                    color: Colors.white,
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: Colors.grey.shade400),
                  ),
                  child: _previewBusy && _previewPng == null
                      ? const SizedBox(width: 180, height: 100, child: Center(child: CircularProgressIndicator()))
                      : (_previewPng != null
                          ? Image.memory(_previewPng!, fit: BoxFit.contain)
                          : const SizedBox(width: 180, height: 100)),
                ),
              ),
            ),
            Expanded(
              child: ListView(
                controller: sc,
                padding: const EdgeInsets.all(14),
                children: [
                  TextField(
                    controller: _nameCtrl,
                    decoration: const InputDecoration(
                      labelText: 'Shablon nomi (masalan: Go‘sht 58×40)',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                  ),
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      Expanded(
                        child: TextField(
                          controller: _wCtrl,
                          keyboardType: TextInputType.number,
                          onChanged: (_) => _schedulePreview(),
                          decoration: const InputDecoration(
                            labelText: 'Eni (mm)',
                            border: OutlineInputBorder(),
                            isDense: true,
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: TextField(
                          controller: _hCtrl,
                          keyboardType: TextInputType.number,
                          onChanged: (_) => _schedulePreview(),
                          decoration: const InputDecoration(
                            labelText: "Bo'yi (mm)",
                            border: OutlineInputBorder(),
                            isDense: true,
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: TextField(
                          controller: _gapCtrl,
                          keyboardType: TextInputType.number,
                          decoration: const InputDecoration(
                            labelText: 'Orasi (mm)',
                            border: OutlineInputBorder(),
                            isDense: true,
                          ),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 10),
                  TextField(
                    controller: _headerCtrl,
                    onChanged: (_) => _schedulePreview(),
                    decoration: const InputDecoration(
                      labelText: "Tepa sarlavha / Do'kon nomi (ixtiyoriy, masalan: IFTIXOR)",
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                  ),
                  const SizedBox(height: 10),
                  const Text(
                    '🔤 Shrift turi',
                    style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700),
                  ),
                  const SizedBox(height: 6),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      for (final f in _kLabelFonts)
                        ChoiceChip(
                          label: Text(f['name']!),
                          selected: _fontFamily == f['id'],
                          onSelected: (_) {
                            setState(() => _fontFamily = f['id']!);
                            _schedulePreview();
                          },
                        ),
                    ],
                  ),
                  const SizedBox(height: 10),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      FilterChip(
                        label: const Text('Nomi'),
                        selected: _showName,
                        onSelected: (v) {
                          setState(() => _showName = v);
                          _schedulePreview();
                        },
                      ),
                      FilterChip(
                        label: const Text('Narx'),
                        selected: _showPrice,
                        onSelected: (v) {
                          setState(() => _showPrice = v);
                          _schedulePreview();
                        },
                      ),
                      FilterChip(
                        label: const Text("so'm yozuvi"),
                        selected: _showCurrency,
                        onSelected: (v) {
                          setState(() => _showCurrency = v);
                          _schedulePreview();
                        },
                      ),
                      FilterChip(
                        label: const Text('Shtrix-kod'),
                        selected: _showBarcode,
                        onSelected: (v) {
                          setState(() => _showBarcode = v);
                          _schedulePreview();
                        },
                      ),
                      FilterChip(
                        label: const Text('Artikul'),
                        selected: _showArticle,
                        onSelected: (v) {
                          setState(() => _showArticle = v);
                          _schedulePreview();
                        },
                      ),
                      FilterChip(
                        label: const Text('Sana'),
                        selected: _showDate,
                        onSelected: (v) {
                          setState(() => _showDate = v);
                          _schedulePreview();
                        },
                      ),
                      FilterChip(
                        label: const Text('Ramka'),
                        selected: _showBorder,
                        onSelected: (v) {
                          setState(() => _showBorder = v);
                          _schedulePreview();
                        },
                      ),
                      FilterChip(
                        label: const Text('90° burish'),
                        selected: _rot90,
                        onSelected: (v) {
                          setState(() => _rot90 = v);
                          _schedulePreview();
                        },
                      ),
                    ],
                  ),
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      Expanded(
                        child: TextField(
                          controller: _artPrefixCtrl,
                          onChanged: (_) => _schedulePreview(),
                          decoration: const InputDecoration(
                            labelText: 'Artikul old qo‘shimcha (Art:)',
                            border: OutlineInputBorder(),
                            isDense: true,
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: TextField(
                          controller: _currencyCtrl,
                          onChanged: (_) => _schedulePreview(),
                          decoration: const InputDecoration(
                            labelText: 'Valyuta',
                            border: OutlineInputBorder(),
                            isDense: true,
                          ),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  Text('Nomi shrifti: ${(_nameScale * 100).round()}%', style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700)),
                  Slider(
                    value: _nameScale,
                    min: 0.7,
                    max: 1.5,
                    divisions: 8,
                    onChanged: (v) {
                      setState(() => _nameScale = v);
                      _schedulePreview();
                    },
                  ),
                  Text('Narx shrifti: ${(_priceScale * 100).round()}%', style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700)),
                  Slider(
                    value: _priceScale,
                    min: 0.7,
                    max: 1.5,
                    divisions: 8,
                    onChanged: (v) {
                      setState(() => _priceScale = v);
                      _schedulePreview();
                    },
                  ),
                  Text('Printer chap/o‘ng siljitish (X): ${_offsetX.toStringAsFixed(1)} mm', style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700)),
                  Slider(
                    value: _offsetX,
                    min: -5.0,
                    max: 5.0,
                    divisions: 20,
                    onChanged: (v) {
                      setState(() => _offsetX = v);
                      _schedulePreview();
                    },
                  ),
                  Text('Printer tepa/past siljitish (Y): ${_offsetY.toStringAsFixed(1)} mm', style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700)),
                  Slider(
                    value: _offsetY,
                    min: -5.0,
                    max: 5.0,
                    divisions: 20,
                    onChanged: (v) {
                      setState(() => _offsetY = v);
                      _schedulePreview();
                    },
                  ),
                  const SizedBox(height: 24),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
