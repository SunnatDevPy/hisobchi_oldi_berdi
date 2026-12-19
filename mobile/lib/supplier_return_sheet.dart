import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';

import 'api_client.dart';
import 'theme.dart';

/// Modal bottom sheet to record or edit a Supplier Return (Postavshikka vozvrat):
/// - Mode 1: Pul qaytarildi (Naqd -> increases expected_cash, or Karta / O'tkazma)
/// - Mode 2: Nakladnoy bilan qaytarish (optional return-nakladnoy photo + AI OCR,
///           Naqd refund OR deduct directly from an unpaid supplier debt nakladnoy)
class SupplierReturnSheet extends StatefulWidget {
  final HisobchiApiClient api;
  final List<String> knownSuppliers;
  final List<NakladnoyItem> unpaidDebts;
  final bool defaultSendToGroup;
  final SupplierReturnItem? existing;
  final void Function(String, {bool isError}) showSnack;

  const SupplierReturnSheet({
    super.key,
    required this.api,
    this.knownSuppliers = const [],
    this.unpaidDebts = const [],
    this.defaultSendToGroup = true,
    this.existing,
    required this.showSnack,
  });

  @override
  State<SupplierReturnSheet> createState() => _SupplierReturnSheetState();
}

class _SupplierReturnSheetState extends State<SupplierReturnSheet> {
  final _supCtrl = TextEditingController();
  final _amtCtrl = TextEditingController();
  final _noteCtrl = TextEditingController();
  final _picker = ImagePicker();

  String _returnMode = 'cash_refund'; // cash_refund | nakladnoy
  String _refundMethod = 'cash'; // cash | card | transfer | offset
  int? _linkedNakladnoyId;
  bool _sendToGroup = true;
  Uint8List? _photoBytes;
  String _photoName = 'vozvrat.jpg';
  bool _aiBusy = false;
  bool _saving = false;

  bool get _isEdit => widget.existing != null;

  @override
  void initState() {
    super.initState();
    _sendToGroup = widget.defaultSendToGroup;
    final ex = widget.existing;
    if (ex != null) {
      _supCtrl.text = ex.supplierName;
      _amtCtrl.text = ex.amount.round().toString();
      _noteCtrl.text = ex.note;
      _returnMode = ex.returnMode;
      _refundMethod = ex.refundMethod;
      _linkedNakladnoyId = ex.linkedNakladnoyId;
    }
  }

  @override
  void dispose() {
    _supCtrl.dispose();
    _amtCtrl.dispose();
    _noteCtrl.dispose();
    super.dispose();
  }

  double get _parsedAmount {
    final clean = _amtCtrl.text.replaceAll(RegExp(r'[^0-9.]'), '');
    return double.tryParse(clean) ?? 0.0;
  }

  List<NakladnoyItem> get _matchingDebts {
    final q = _supCtrl.text.trim().toLowerCase();
    if (q.isEmpty) return widget.unpaidDebts;
    final filtered = widget.unpaidDebts
        .where((d) => d.supplierName.toLowerCase().contains(q))
        .toList();
    return filtered.isNotEmpty ? filtered : widget.unpaidDebts;
  }

  Future<void> _pickPhoto(ImageSource source) async {
    try {
      final xf = await _picker.pickImage(
        source: source,
        maxWidth: 1600,
        imageQuality: 85,
      );
      if (xf == null) return;
      final bytes = await xf.readAsBytes();
      if (!mounted) return;
      setState(() {
        _photoBytes = bytes;
        _photoName = xf.name.isNotEmpty ? xf.name : 'vozvrat.jpg';
      });
    } catch (e) {
      if (mounted) widget.showSnack('Rasm tanlashda xato: $e', isError: true);
    }
  }

  Future<void> _runAiOnPhoto() async {
    final raw = _photoBytes;
    if (raw == null || _aiBusy) return;
    setState(() => _aiBusy = true);
    try {
      final res = await widget.api.extractFromPhoto(
        raw,
        filename: _photoName,
      );
      if (!mounted) return;
      setState(() {
        if ((res.supplierName ?? '').trim().isNotEmpty &&
            _supCtrl.text.trim().isEmpty) {
          _supCtrl.text = res.supplierName!.trim();
        }
        if ((res.amount ?? 0) > 0 && _parsedAmount <= 0) {
          _amtCtrl.text = res.amount!.round().toString();
        }
        _aiBusy = false;
      });
      widget.showSnack('✨ AI vozvrat nakladnoyni o‘qidi!');
    } catch (e) {
      if (!mounted) return;
      setState(() => _aiBusy = false);
      widget.showSnack('AI o‘qishda xato: $e', isError: true);
    }
  }

  Future<void> _submit() async {
    final sup = _supCtrl.text.trim();
    final amt = _parsedAmount;
    if (sup.isEmpty) {
      widget.showSnack('Postavshik nomini kiriting', isError: true);
      return;
    }
    if (amt <= 0) {
      widget.showSnack('Summani to‘g‘ri kiriting', isError: true);
      return;
    }
    setState(() => _saving = true);
    try {
      if (_isEdit) {
        await widget.api.updateSupplierReturn(
          widget.existing!.id,
          supplierName: sup,
          amount: amt,
          returnMode: _returnMode,
          refundMethod: _refundMethod,
          note: _noteCtrl.text.trim(),
        );
      } else {
        await widget.api.createSupplierReturn(
          supplierName: sup,
          amount: amt,
          returnMode: _returnMode,
          refundMethod: _refundMethod,
          linkedNakladnoyId:
              _refundMethod == 'offset' ? _linkedNakladnoyId : null,
          note: _noteCtrl.text.trim(),
          sendToGroup: _sendToGroup,
          photoBytes: _photoBytes,
          photoFilename: _photoName,
        );
      }
      if (!mounted) return;
      Navigator.pop(context, true);
    } catch (e) {
      if (!mounted) return;
      setState(() => _saving = false);
      widget.showSnack('Saqlashda xato: $e', isError: true);
    }
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final bottomInset = MediaQuery.of(context).viewInsets.bottom;
    final amt = _parsedAmount;
    final debts = _matchingDebts;

    return Padding(
      padding: EdgeInsets.only(bottom: bottomInset),
      child: DraggableScrollableSheet(
        initialChildSize: 0.86,
        minChildSize: 0.55,
        maxChildSize: 0.96,
        expand: false,
        builder: (ctx, sc) => Material(
          color: cs.surface,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(22)),
          child: Column(
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 12, 8, 8),
                child: Row(
                  children: [
                    Container(
                      padding: const EdgeInsets.all(8),
                      decoration: BoxDecoration(
                        color: AppTokens.cashGreen.withValues(alpha: 0.14),
                        borderRadius: BorderRadius.circular(12),
                      ),
                      child: const Icon(
                        Icons.assignment_return_rounded,
                        color: AppTokens.cashGreen,
                        size: 22,
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            _isEdit
                                ? 'Vozvratni tahrirlash'
                                : 'Postavshikka vozvrat',
                            style: const TextStyle(
                              fontSize: 17,
                              fontWeight: FontWeight.w900,
                            ),
                          ),
                          const Text(
                            "Pul qaytariladi yoki nakladnoy bilan qaytarish",
                            style: TextStyle(fontSize: 12, color: Colors.grey),
                          ),
                        ],
                      ),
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
                child: ListView(
                  controller: sc,
                  padding: const EdgeInsets.all(16),
                  children: [
                    // 1. Return mode toggle
                    SegmentedButton<String>(
                      segments: const [
                        ButtonSegment(
                          value: 'cash_refund',
                          label: Text('💵 Pul qaytarildi'),
                        ),
                        ButtonSegment(
                          value: 'nakladnoy',
                          label: Text('📄 Nakladnoy bilan'),
                        ),
                      ],
                      selected: {_returnMode},
                      onSelectionChanged: (sel) {
                        final m = sel.first;
                        setState(() {
                          _returnMode = m;
                          if (m == 'cash_refund' && _refundMethod == 'offset') {
                            _refundMethod = 'cash';
                          }
                        });
                      },
                    ),
                    const SizedBox(height: 14),

                    // 2. Photo attachment for Nakladnoy return mode
                    if (_returnMode == 'nakladnoy' && !_isEdit) ...[
                      Container(
                        padding: const EdgeInsets.all(12),
                        decoration: BoxDecoration(
                          color: cs.surfaceContainerHighest.withValues(alpha: 0.45),
                          borderRadius: BorderRadius.circular(14),
                          border: Border.all(
                            color: cs.outlineVariant.withValues(alpha: 0.5),
                          ),
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            const Text(
                              '📷 Vozvrat nakladnoy rasmi (ixtiyoriy)',
                              style: TextStyle(
                                fontWeight: FontWeight.w700,
                                fontSize: 13,
                              ),
                            ),
                            const SizedBox(height: 8),
                            if (_photoBytes != null) ...[
                              ClipRRect(
                                borderRadius: BorderRadius.circular(10),
                                child: Image.memory(
                                  _photoBytes!,
                                  height: 150,
                                  fit: BoxFit.cover,
                                ),
                              ),
                              const SizedBox(height: 8),
                              Row(
                                children: [
                                  Expanded(
                                    child: FilledButton.tonalIcon(
                                      onPressed: _aiBusy ? null : _runAiOnPhoto,
                                      icon: _aiBusy
                                          ? const SizedBox(
                                              width: 15,
                                              height: 15,
                                              child: CircularProgressIndicator(
                                                  strokeWidth: 2),
                                            )
                                          : const Icon(Icons.auto_awesome_rounded,
                                              size: 17),
                                      label: Text(_aiBusy
                                          ? 'AI o‘qimoqda...'
                                          : 'AI bilan to‘ldirish'),
                                    ),
                                  ),
                                  const SizedBox(width: 8),
                                  IconButton(
                                    tooltip: "Rasmni o'chirish",
                                    onPressed: () =>
                                        setState(() => _photoBytes = null),
                                    icon: const Icon(Icons.delete_outline_rounded),
                                  ),
                                ],
                              ),
                            ] else
                              Row(
                                children: [
                                  Expanded(
                                    child: OutlinedButton.icon(
                                      onPressed: () =>
                                          _pickPhoto(ImageSource.camera),
                                      icon: const Icon(Icons.camera_alt_rounded,
                                          size: 18),
                                      label: const Text('Kamera'),
                                    ),
                                  ),
                                  const SizedBox(width: 8),
                                  Expanded(
                                    child: OutlinedButton.icon(
                                      onPressed: () =>
                                          _pickPhoto(ImageSource.gallery),
                                      icon: const Icon(Icons.photo_library_rounded,
                                          size: 18),
                                      label: const Text('Galereya'),
                                    ),
                                  ),
                                ],
                              ),
                          ],
                        ),
                      ),
                      const SizedBox(height: 14),
                    ],

                    // 3. Supplier autocomplete
                    Autocomplete<String>(
                      initialValue: TextEditingValue(text: _supCtrl.text),
                      optionsBuilder: (val) {
                        final q = val.text.trim().toLowerCase();
                        if (q.isEmpty) return widget.knownSuppliers.take(12);
                        return widget.knownSuppliers
                            .where((s) => s.toLowerCase().contains(q))
                            .take(12);
                      },
                      onSelected: (picked) {
                        _supCtrl.text = picked;
                        setState(() {});
                      },
                      fieldViewBuilder: (ctx, ctrl, focus, onSubmit) {
                        if (ctrl.text != _supCtrl.text) {
                          ctrl.text = _supCtrl.text;
                          ctrl.selection = TextSelection.collapsed(
                              offset: ctrl.text.length);
                        }
                        return TextField(
                          controller: ctrl,
                          focusNode: focus,
                          onChanged: (v) {
                            _supCtrl.text = v;
                            setState(() {});
                          },
                          decoration: const InputDecoration(
                            labelText: '🏢 Postavshik nomi',
                            hintText: 'Masalan: Coca Cola, Milk House...',
                            border: OutlineInputBorder(),
                          ),
                        );
                      },
                    ),
                    const SizedBox(height: 12),

                    // 4. Return amount
                    TextField(
                      controller: _amtCtrl,
                      keyboardType: TextInputType.number,
                      onChanged: (_) => setState(() {}),
                      style: const TextStyle(
                        fontSize: 20,
                        fontWeight: FontWeight.w900,
                      ),
                      decoration: InputDecoration(
                        labelText: "💰 Qaytarilgan summa (so'm)",
                        hintText: 'Masalan: 350000',
                        border: const OutlineInputBorder(),
                        suffixText: amt > 0 ? formatUzs(amt) : null,
                      ),
                    ),
                    const SizedBox(height: 14),

                    // 5. Settlement / refund method
                    const Text(
                      'Hisob-kitob turi:',
                      style:
                          TextStyle(fontWeight: FontWeight.w800, fontSize: 13),
                    ),
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 8,
                      runSpacing: 6,
                      children: [
                        ChoiceChip(
                          label: const Text('💵 Naqd (+pulim)'),
                          selected: _refundMethod == 'cash',
                          onSelected: (_) =>
                              setState(() => _refundMethod = 'cash'),
                        ),
                        ChoiceChip(
                          label: const Text('💳 Karta'),
                          selected: _refundMethod == 'card',
                          onSelected: (_) =>
                              setState(() => _refundMethod = 'card'),
                        ),
                        ChoiceChip(
                          label: const Text("🏦 O'tkazma"),
                          selected: _refundMethod == 'transfer',
                          onSelected: (_) =>
                              setState(() => _refundMethod = 'transfer'),
                        ),
                        if (_returnMode == 'nakladnoy')
                          ChoiceChip(
                            label: const Text('📋 Qarzdan ayirish'),
                            selected: _refundMethod == 'offset',
                            onSelected: (_) =>
                                setState(() => _refundMethod = 'offset'),
                          ),
                      ],
                    ),
                    const SizedBox(height: 10),

                    // Live balance effect banner
                    Container(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 12, vertical: 10),
                      decoration: BoxDecoration(
                        color: _refundMethod == 'cash'
                            ? AppTokens.cashGreen.withValues(alpha: 0.13)
                            : cs.surfaceContainerHighest.withValues(alpha: 0.5),
                        borderRadius: BorderRadius.circular(12),
                        border: Border.all(
                          color: _refundMethod == 'cash'
                              ? AppTokens.cashGreen.withValues(alpha: 0.45)
                              : cs.outlineVariant.withValues(alpha: 0.4),
                        ),
                      ),
                      child: Row(
                        children: [
                          Icon(
                            _refundMethod == 'cash'
                                ? Icons.trending_up_rounded
                                : Icons.info_outline_rounded,
                            size: 18,
                            color: _refundMethod == 'cash'
                                ? AppTokens.cashGreen
                                : cs.primary,
                          ),
                          const SizedBox(width: 8),
                          Expanded(
                            child: Text(
                              _refundMethod == 'cash'
                                  ? (amt > 0
                                      ? "Qo'ldagi pulingiz +${formatUzs(amt, withCurrency: true)} ga ko'payadi"
                                      : "Naqd pul qo'ldagi balansingizga (+) qo'shiladi")
                                  : (_refundMethod == 'offset'
                                      ? "Tanlangan qarz nakladnoydan ayiriladi (qo'ldagi naqd pul o'zgarmaydi)"
                                      : "Karta/O'tkazma vozvrati sifatida statistikaga yoziladi"),
                              style: TextStyle(
                                fontSize: 12.5,
                                fontWeight: FontWeight.w700,
                                color: _refundMethod == 'cash'
                                    ? AppTokens.cashGreen
                                    : null,
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),

                    // Optional debt picker when refundMethod == offset
                    if (_refundMethod == 'offset' &&
                        !_isEdit &&
                        debts.isNotEmpty) ...[
                      const SizedBox(height: 12),
                      DropdownButtonFormField<int?>(
                        value: debts.any((d) => d.id == _linkedNakladnoyId)
                            ? _linkedNakladnoyId
                            : null,
                        isExpanded: true,
                        decoration: const InputDecoration(
                          labelText: '📋 Qaysi qarz nakladnoydan ayirilsin?',
                          border: OutlineInputBorder(),
                          isDense: true,
                        ),
                        items: [
                          const DropdownMenuItem<int?>(
                            value: null,
                            child: Text('Umumiy nakladnoy vozvrati (bog‘lamasdan)'),
                          ),
                          ...debts.take(20).map(
                                (d) => DropdownMenuItem<int?>(
                                  value: d.id,
                                  child: Text(
                                    '#${d.id} • ${d.supplierName} — ${formatUzs(d.amount, withCurrency: true)}',
                                    overflow: TextOverflow.ellipsis,
                                  ),
                                ),
                              ),
                        ],
                        onChanged: (v) {
                          setState(() {
                            _linkedNakladnoyId = v;
                            if (v != null && _supCtrl.text.trim().isEmpty) {
                              final picked = debts.firstWhere((d) => d.id == v);
                              _supCtrl.text = picked.supplierName;
                            }
                          });
                        },
                      ),
                    ],
                    const SizedBox(height: 12),

                    // 6. Note + quick reason chips
                    TextField(
                      controller: _noteCtrl,
                      maxLines: 2,
                      decoration: const InputDecoration(
                        labelText: '📝 Sabab / izoh (ixtiyoriy)',
                        hintText: "Masalan: Muddati o'tgan mahsulot",
                        border: OutlineInputBorder(),
                      ),
                    ),
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 6,
                      runSpacing: 4,
                      children: [
                        for (final reason in const [
                          "Muddati o'tgan",
                          'Sifatsiz tovar',
                          'Ortiqcha kelgan',
                          'Almashtirish',
                        ])
                          ActionChip(
                            label: Text(reason, style: const TextStyle(fontSize: 12)),
                            onPressed: () => setState(() => _noteCtrl.text = reason),
                          ),
                      ],
                    ),
                    if (!_isEdit) ...[
                      const SizedBox(height: 8),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text(
                          'Telegram guruhga yuborish',
                          style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700),
                        ),
                        value: _sendToGroup,
                        onChanged: (v) => setState(() => _sendToGroup = v),
                      ),
                    ],
                    const SizedBox(height: 12),
                    FilledButton.icon(
                      onPressed: _saving ? null : _submit,
                      style: FilledButton.styleFrom(
                        minimumSize: const Size.fromHeight(48),
                      ),
                      icon: _saving
                          ? const SizedBox(
                              width: 18,
                              height: 18,
                              child: CircularProgressIndicator(
                                  strokeWidth: 2, color: Colors.white),
                            )
                          : const Icon(Icons.check_circle_rounded),
                      label: Text(
                        _saving
                            ? 'Saqlanmoqda...'
                            : (_isEdit
                                ? 'Saqlash'
                                : '↩️ Vozvratni saqlash'),
                        style: const TextStyle(
                            fontSize: 15, fontWeight: FontWeight.w800),
                      ),
                    ),
                    const SizedBox(height: 16),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Detail bottom sheet for viewing, editing, or deleting an existing SupplierReturnItem.
class SupplierReturnDetailSheet extends StatefulWidget {
  final HisobchiApiClient api;
  final SupplierReturnItem item;
  final bool canEdit;
  final VoidCallback onEdit;
  final Future<void> Function() onDelete;

  const SupplierReturnDetailSheet({
    super.key,
    required this.api,
    required this.item,
    required this.canEdit,
    required this.onEdit,
    required this.onDelete,
  });

  @override
  State<SupplierReturnDetailSheet> createState() =>
      _SupplierReturnDetailSheetState();
}

class _SupplierReturnDetailSheetState extends State<SupplierReturnDetailSheet> {
  Uint8List? _photo;
  bool _loadingPhoto = false;
  bool _deleting = false;

  @override
  void initState() {
    super.initState();
    if (widget.item.hasPhoto) {
      _loadPhoto();
    }
  }

  Future<void> _loadPhoto() async {
    setState(() => _loadingPhoto = true);
    try {
      final bytes = await widget.api.getSupplierReturnPhotoBytes(widget.item.id);
      if (mounted) setState(() => _photo = bytes);
    } catch (_) {
    } finally {
      if (mounted) setState(() => _loadingPhoto = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final it = widget.item;
    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(18, 14, 18, 20),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  const Icon(Icons.assignment_return_rounded,
                      color: AppTokens.cashGreen),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      'Vozvrat #${it.id} — ${it.supplierName}',
                      style: const TextStyle(
                          fontSize: 16.5, fontWeight: FontWeight.w900),
                    ),
                  ),
                  IconButton(
                    icon: const Icon(Icons.close_rounded),
                    onPressed: () => Navigator.pop(context),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Text(
                '+${formatUzs(it.amount, withCurrency: true)}',
                style: const TextStyle(
                  fontSize: 26,
                  fontWeight: FontWeight.w900,
                  color: AppTokens.cashGreen,
                ),
              ),
              const SizedBox(height: 8),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                children: [
                  Chip(label: Text(it.modeLabel)),
                  Chip(label: Text(it.methodLabel)),
                  if (it.inGroup) const Chip(label: Text('📨 Guruhda')),
                  if (it.createdByName != null && it.createdByName!.isNotEmpty)
                    Chip(label: Text('👤 ${it.createdByName}')),
                ],
              ),
              const SizedBox(height: 6),
              Text(
                '🕒 ${it.createdAt}',
                style: const TextStyle(fontSize: 12.5, color: Colors.grey),
              ),
              if (it.note.isNotEmpty) ...[
                const SizedBox(height: 8),
                Text('📝 ${it.note}', style: const TextStyle(fontSize: 13.5)),
              ],
              if (_loadingPhoto) ...[
                const SizedBox(height: 12),
                const Center(child: CircularProgressIndicator()),
              ] else if (_photo != null) ...[
                const SizedBox(height: 12),
                ClipRRect(
                  borderRadius: BorderRadius.circular(12),
                  child: Image.memory(_photo!, fit: BoxFit.contain),
                ),
              ],
              if (widget.canEdit) ...[
                const SizedBox(height: 16),
                Row(
                  children: [
                    Expanded(
                      child: OutlinedButton.icon(
                        onPressed: () {
                          Navigator.pop(context);
                          widget.onEdit();
                        },
                        icon: const Icon(Icons.edit_rounded, size: 18),
                        label: const Text('Tahrirlash'),
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: FilledButton.tonalIcon(
                        style: FilledButton.styleFrom(
                          foregroundColor: Colors.redAccent,
                        ),
                        onPressed: _deleting
                            ? null
                            : () async {
                                setState(() => _deleting = true);
                                await widget.onDelete();
                                if (context.mounted) Navigator.pop(context);
                              },
                        icon: const Icon(Icons.delete_outline_rounded, size: 18),
                        label: Text(_deleting ? '...' : "O'chirish"),
                      ),
                    ),
                  ],
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}
