import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'api_client.dart';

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
  bool _searching = false;

  List<Map<String, dynamic>> _stations = const [];
  List<Map<String, dynamic>> _templates = const [];
  List<Map<String, dynamic>> _jobs = const [];
  List<Map<String, dynamic>> _products = const [];

  int? _selectedStationId;
  String _selectedPrinter = '';
  String _templateSlug = '58x40';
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

  Future<void> _loadInitial() async {
    setState(() => _loading = true);
    try {
      final results = await Future.wait([
        widget.api.getPrintStations(),
        widget.api.getPrintTemplates(),
        widget.api.getPrintJobs(limit: 12),
        widget.api.getYesposProducts(limit: 40),
      ]);
      if (!mounted) return;
      final stations = results[0] as List<Map<String, dynamic>>;
      final templates = results[1] as List<Map<String, dynamic>>;
      final jobs = results[2] as List<Map<String, dynamic>>;
      final prodMap = results[3] as Map<String, dynamic>;
      final products = ((prodMap['items'] as List?) ?? const [])
          .whereType<Map<String, dynamic>>()
          .toList();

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
        _products = products;
        _selectedStationId = stId;
        _selectedPrinter = printer;
        _loading = false;
      });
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
    _searchDebounce = Timer(const Duration(milliseconds: 280), () async {
      if (!mounted) return;
      setState(() => _searching = true);
      try {
        final data = await widget.api.getYesposProducts(q: q, limit: 40);
        if (!mounted) return;
        setState(() {
          _products = ((data['items'] as List?) ?? const [])
              .whereType<Map<String, dynamic>>()
              .toList();
          _searching = false;
        });
      } catch (_) {
        if (mounted) setState(() => _searching = false);
      }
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

  void _addProductToQueue(Map<String, dynamic> p) {
    final item = _productToItem(p);
    setState(() {
      final existingIdx = _queue.indexWhere(
        (x) => x.name == item.name && x.sku == item.sku && x.price == item.price,
      );
      if (existingIdx >= 0) {
        _queue[existingIdx].qty += 1;
      } else {
        _queue.add(item);
      }
    });
    _refreshPreview();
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

                        // 2. OkaPOS Label Template & Size Picker + Live Preview
                        Card(
                          child: Padding(
                            padding: const EdgeInsets.all(12),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                const Text(
                                  '📐 Etiketka o‘lchami va dizayni (OkaPOS)',
                                  style: TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5),
                                ),
                                const SizedBox(height: 8),
                                Wrap(
                                  spacing: 6,
                                  runSpacing: 6,
                                  children: [
                                    for (final t in _templates)
                                      ChoiceChip(
                                        label: Text((t['name'] ?? t['slug']).toString()),
                                        selected: _templateSlug == t['slug'],
                                        onSelected: (_) {
                                          setState(() => _templateSlug = t['slug'].toString());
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
                                          Text(
                                            '${_queue[i].qty}',
                                            style: const TextStyle(fontWeight: FontWeight.w900),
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

                        // 4. YesPOS Product Search & Picker
                        Card(
                          child: Padding(
                            padding: const EdgeInsets.all(12),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.stretch,
                              children: [
                                Row(
                                  children: [
                                    const Expanded(
                                      child: Text(
                                        '📦 YesPOS mahsulotlardan tanlash',
                                        style: TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5),
                                      ),
                                    ),
                                    TextButton.icon(
                                      onPressed: _showManualItemDialog,
                                      icon: const Icon(Icons.edit_note_rounded, size: 18),
                                      label: const Text("Qo'lda"),
                                    ),
                                  ],
                                ),
                                const SizedBox(height: 6),
                                TextField(
                                  controller: _searchCtrl,
                                  onChanged: _onSearchChanged,
                                  decoration: InputDecoration(
                                    hintText: 'Nomi, artikul yoki shtrix-kod bo‘yicha qidirish...',
                                    prefixIcon: const Icon(Icons.search_rounded),
                                    suffixIcon: _searching
                                        ? const Padding(
                                            padding: EdgeInsets.all(12),
                                            child: SizedBox(
                                              width: 16,
                                              height: 16,
                                              child: CircularProgressIndicator(strokeWidth: 2),
                                            ),
                                          )
                                        : (_searchCtrl.text.isNotEmpty
                                            ? IconButton(
                                                icon: const Icon(Icons.clear_rounded),
                                                onPressed: () {
                                                  _searchCtrl.clear();
                                                  _onSearchChanged('');
                                                },
                                              )
                                            : null),
                                    isDense: true,
                                    border: const OutlineInputBorder(),
                                  ),
                                ),
                                const SizedBox(height: 8),
                                if (_products.isEmpty)
                                  const Padding(
                                    padding: EdgeInsets.symmetric(vertical: 16),
                                    child: Text(
                                      'Mahsulot topilmadi',
                                      textAlign: TextAlign.center,
                                      style: TextStyle(color: Colors.grey),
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
                                        "${(p['sku'] ?? '').toString().isNotEmpty ? ' • Art: ${p['sku']}' : ''}",
                                      ),
                                      trailing: IconButton(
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
