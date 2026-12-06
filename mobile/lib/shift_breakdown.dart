// Shift money breakdown card ("Pul qayerga ketdi") and the tap-to-sum
// "Hisoblash" sheet. Kept separate from main.dart so the existing UI stays as is.

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'api_client.dart';
import 'theme.dart';

const Color _oldDebtColor = AppTokens.debtAmber;
const Color _todayColor = AppTokens.cashGreen;
const Color _expenseColor = AppTokens.transferPurple;

/// Default Amallar order: old debts paid in this shift first (latest payment on
/// top), then the shift's own nakladnoys, newest first.
int compareAmallarDefault(NakladnoyItem a, NakladnoyItem b) {
  if (a.isOldDebtPayment != b.isOldDebtPayment) {
    return a.isOldDebtPayment ? -1 : 1;
  }
  if (a.isOldDebtPayment) {
    final byPaid = (b.paidAt ?? b.createdAt).compareTo(a.paidAt ?? a.createdAt);
    if (byPaid != 0) return byPaid;
  }
  return b.id.compareTo(a.id);
}

/// '2026-12-04' -> '04.12' (+ ' (kecha)' when it is the day before [reportDate]).
String shortDayLabel(String isoDate, {String reportDate = ''}) {
  final d = DateTime.tryParse(isoDate);
  if (d == null) return isoDate;
  final dd = d.day.toString().padLeft(2, '0');
  final mm = d.month.toString().padLeft(2, '0');
  var label = '$dd.$mm';
  final r = DateTime.tryParse(reportDate);
  if (r != null && r.difference(d).inDays == 1) label += ' (kecha)';
  return label;
}

String _methodLabel(String m) {
  switch (m) {
    case 'card':
      return 'Karta';
    case 'transfer':
      return "O'tkazma";
    case 'kassa':
      return 'Kassa';
    default:
      return 'Naqd';
  }
}

Color _methodColor(String m, bool isDebt) {
  if (isDebt) return AppTokens.debtAmber;
  switch (m) {
    case 'card':
      return AppTokens.cardBlue;
    case 'transfer':
      return AppTokens.transferPurple;
    case 'kassa':
      return AppTokens.brandSky;
    default:
      return AppTokens.cashGreen;
  }
}

/// "Pul qayerga ketdi" card: inflow − cash given = cash that must remain,
/// with old debts grouped by the day the nakladnoy originally came.
class PaymentBreakdownCard extends StatefulWidget {
  final StatusSummary summary;
  final VoidCallback? onOpenCalculator;

  const PaymentBreakdownCard({
    super.key,
    required this.summary,
    this.onOpenCalculator,
  });

  @override
  State<PaymentBreakdownCard> createState() => _PaymentBreakdownCardState();
}

class _PaymentBreakdownCardState extends State<PaymentBreakdownCard> {
  final Set<String> _openDays = {};

  @override
  Widget build(BuildContext context) {
    final s = widget.summary;
    final b = s.paymentBreakdown;
    if (b == null) return const SizedBox.shrink();
    final secondary = textSecondaryOf(context);
    final cashOut = b.cashOutTotal;
    final (fg, bg, border) = AppTokens.semanticSurface(context, AppTokens.brand);

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                const Figma3DIconBadge(
                  asset: Figma3DIcons.money,
                  size: 30,
                  fallbackIcon: Icons.account_balance_wallet_rounded,
                ),
                const SizedBox(width: 8),
                const Expanded(
                  child: Text(
                    'Pul qayerga ketdi',
                    style:
                        TextStyle(fontSize: 16.5, fontWeight: FontWeight.w900),
                  ),
                ),
                if (widget.onOpenCalculator != null)
                  ActionChip(
                    avatar: const Icon(Icons.calculate_rounded, size: 16),
                    label: const Text('Hisoblash'),
                    onPressed: widget.onOpenCalculator,
                  ),
              ],
            ),
            const SizedBox(height: 12),
            // The one formula a cashier checks by hand.
            Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: bg,
                borderRadius: BorderRadius.circular(14),
                border: Border.all(color: border),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  _formulaRow(context, 'Jami kirim', s.totalAvailableInflow),
                  _formulaRow(context, '− Berilgan naqd', cashOut),
                  Divider(height: 12, color: border),
                  _formulaRow(
                    context,
                    "= Qo'lda qolishi kerak",
                    s.expectedCash,
                    bold: true,
                    color: fg,
                  ),
                ],
              ),
            ),
            if (cashOut > 0) ...[
              const SizedBox(height: 14),
              _stackedBar(b),
            ],
            const SizedBox(height: 12),
            _legendRow(
              context,
              color: _todayColor,
              title: 'Bugungi nakladnoylar',
              subtitle:
                  "${shortDayLabel(s.reportDate)} da kelgan · ${b.todayCashCount} ta · ${_pct(b.todayCashTotal, cashOut)}",
              amount: b.todayCashTotal,
            ),
            const SizedBox(height: 10),
            _legendRow(
              context,
              color: _oldDebtColor,
              title: "Eski qarzlar to'landi",
              subtitle: b.oldDebtCount == 0
                  ? "Bugun eski qarz to'lanmagan"
                  : "Oldingi kunlar · ${b.oldDebtCount} ta · ${_pct(b.oldDebtCashTotal, cashOut)}",
              amount: b.oldDebtCashTotal,
            ),
            if (b.oldDebtNoncashTotal > 0)
              Padding(
                padding: const EdgeInsets.only(left: 20, top: 4),
                child: Text(
                  "+ ${formatUzs(b.oldDebtNoncashTotal)} naqdsiz (karta/o'tkazma) — qo'ldagi pulga ta'sir qilmaydi",
                  style: TextStyle(fontSize: 12.5, color: secondary),
                ),
              ),
            for (final g in b.oldDebtGroups) _dayGroup(context, g),
            if (b.expense > 0) ...[
              const SizedBox(height: 10),
              _legendRow(
                context,
                color: _expenseColor,
                title: 'Xarajat',
                subtitle: _pct(b.expense, cashOut),
                amount: b.expense,
              ),
            ],
            const Divider(height: 24),
            _totalRow(context, 'Jami berildi (naqd)', cashOut),
            const SizedBox(height: 14),
            _infoTile(
              context,
              base: AppTokens.debtAmber,
              title: 'Bugun qarzga qoldi',
              subtitle:
                  "${b.newDebtCount} ta · barcha ochiq qarzlar: ${s.allUnpaidDebtCount} ta — ${formatUzs(s.allUnpaidDebtTotal)}",
              amount: b.newDebtTotal,
            ),
            if (b.settledLaterCount > 0) ...[
              const SizedBox(height: 8),
              _infoTile(
                context,
                base: AppTokens.brandOrchid,
                title: "Qarz edi · keyin to'landi",
                subtitle: [
                  '${b.settledLaterCount} ta',
                  for (final g in b.settledLaterGroups)
                    if (g.date.isNotEmpty)
                      "${shortDayLabel(g.date)} da (${g.count} ta)",
                ].join(' · '),
                amount: b.settledLaterTotal,
              ),
            ],
            if (s.totalCardSpent + s.totalTransferSpent + s.totalKassaSpent >
                0) ...[
              const SizedBox(height: 8),
              _infoTile(
                context,
                base: AppTokens.cardBlue,
                title: "Naqdsiz to'lovlar",
                subtitle: [
                  if (s.totalCardSpent > 0)
                    'Karta ${formatUzs(s.totalCardSpent)}',
                  if (s.totalTransferSpent > 0)
                    "O'tkazma ${formatUzs(s.totalTransferSpent)}",
                  if (s.totalKassaSpent > 0)
                    'Kassa ${formatUzs(s.totalKassaSpent)}',
                ].join(' · '),
                amount: s.totalCardSpent +
                    s.totalTransferSpent +
                    s.totalKassaSpent,
              ),
            ],
          ],
        ),
      ),
    );
  }

  String _pct(double part, double whole) =>
      whole <= 0 ? '0%' : '${(part / whole * 100).round()}%';

  Widget _formulaRow(
    BuildContext context,
    String label,
    double value, {
    bool bold = false,
    Color? color,
  }) {
    final style = TextStyle(
      fontSize: bold ? 15.5 : 14,
      fontWeight: bold ? FontWeight.w900 : FontWeight.w600,
      color: color,
      fontFeatures: AppTokens.tabularNums,
    );
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 2),
      child: Row(
        children: [
          Expanded(child: Text(label, style: style)),
          Text(formatUzs(value), style: style),
        ],
      ),
    );
  }

  Widget _stackedBar(PaymentBreakdown b) {
    final parts = <(double, Color)>[
      (b.todayCashTotal, _todayColor),
      (b.oldDebtCashTotal, _oldDebtColor),
      (b.expense, _expenseColor),
    ].where((p) => p.$1 > 0).toList();
    return ClipRRect(
      borderRadius: BorderRadius.circular(99),
      child: SizedBox(
        height: 12,
        child: Row(
          children: [
            for (var i = 0; i < parts.length; i++) ...[
              if (i > 0) const SizedBox(width: 2),
              Expanded(
                flex: (parts[i].$1 / 1000).round().clamp(1, 1 << 30),
                child: ColoredBox(color: parts[i].$2),
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _legendRow(
    BuildContext context, {
    required Color color,
    required String title,
    required String subtitle,
    required double amount,
  }) {
    return Row(
      children: [
        Container(
          width: 10,
          height: 10,
          decoration: BoxDecoration(
            color: color,
            borderRadius: BorderRadius.circular(3),
          ),
        ),
        const SizedBox(width: 10),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                title,
                style:
                    const TextStyle(fontSize: 14.5, fontWeight: FontWeight.w800),
              ),
              Text(
                subtitle,
                style: TextStyle(fontSize: 12.5, color: textSecondaryOf(context)),
              ),
            ],
          ),
        ),
        Text(
          formatUzs(amount),
          style: const TextStyle(
            fontSize: 14.5,
            fontWeight: FontWeight.w900,
            fontFeatures: AppTokens.tabularNums,
          ),
        ),
      ],
    );
  }

  Widget _dayGroup(BuildContext context, OldDebtDayGroup g) {
    final open = _openDays.contains(g.date);
    final (fg, bg, border) =
        AppTokens.semanticSurface(context, AppTokens.debtAmber);
    return Padding(
      padding: const EdgeInsets.only(left: 20, top: 6),
      child: Container(
        decoration: BoxDecoration(
          color: bg,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: border),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            InkWell(
              borderRadius: BorderRadius.circular(12),
              onTap: () => setState(() {
                open ? _openDays.remove(g.date) : _openDays.add(g.date);
              }),
              child: ConstrainedBox(
                constraints: const BoxConstraints(minHeight: 44),
                child: Padding(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                  child: Row(
                    children: [
                      AnimatedRotation(
                        turns: open ? 0.25 : 0,
                        duration: const Duration(milliseconds: 180),
                        child:
                            Icon(Icons.chevron_right_rounded, size: 20, color: fg),
                      ),
                      const SizedBox(width: 4),
                      Expanded(
                        child: Text(
                          "${shortDayLabel(g.date, reportDate: widget.summary.reportDate)} nakladnoylari · ${g.count} ta",
                          style: const TextStyle(
                            fontSize: 13.5,
                            fontWeight: FontWeight.w800,
                          ),
                        ),
                      ),
                      Text(
                        formatUzs(g.total),
                        style: TextStyle(
                          fontSize: 13.5,
                          fontWeight: FontWeight.w900,
                          color: fg,
                          fontFeatures: AppTokens.tabularNums,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
            if (open)
              Padding(
                padding: const EdgeInsets.fromLTRB(34, 0, 10, 10),
                child: Column(
                  children: [
                    for (final it in g.items)
                      Padding(
                        padding: const EdgeInsets.only(top: 4),
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(
                                '${it.supplier} · #${it.id}${it.partial ? " (qisman)" : ""}${it.method == "cash" ? "" : " · ${_methodLabel(it.method)}"}',
                                style: TextStyle(
                                  fontSize: 12.5,
                                  color: textSecondaryOf(context),
                                ),
                              ),
                            ),
                            Text(
                              formatUzs(it.amount),
                              style: const TextStyle(
                                fontSize: 12.5,
                                fontWeight: FontWeight.w700,
                                fontFeatures: AppTokens.tabularNums,
                              ),
                            ),
                          ],
                        ),
                      ),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _totalRow(BuildContext context, String label, double value) => Row(
        children: [
          Expanded(
            child: Text(
              label,
              style: const TextStyle(fontSize: 15.5, fontWeight: FontWeight.w900),
            ),
          ),
          Text(
            formatUzs(value, withCurrency: true),
            style: const TextStyle(
              fontSize: 15.5,
              fontWeight: FontWeight.w900,
              fontFeatures: AppTokens.tabularNums,
            ),
          ),
        ],
      );

  Widget _infoTile(
    BuildContext context, {
    required Color base,
    required String title,
    required String subtitle,
    required double amount,
  }) {
    final (fg, bg, border) = AppTokens.semanticSurface(context, base);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: border),
      ),
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  title,
                  style: TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w800,
                    color: fg,
                  ),
                ),
                Text(
                  subtitle,
                  style:
                      TextStyle(fontSize: 12.5, color: textSecondaryOf(context)),
                ),
              ],
            ),
          ),
          Text(
            formatUzs(amount),
            style: TextStyle(
              fontSize: 14.5,
              fontWeight: FontWeight.w900,
              color: fg,
              fontFeatures: AppTokens.tabularNums,
            ),
          ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Hisoblash rejimi: tap rows to select, the sum adds up live.
// ---------------------------------------------------------------------------

enum CalcSource { nakladnoy, debts, given, kassa }

class _CalcRow {
  final String key;
  final String title;
  final String meta;
  final double amount; // signed: kassa outflows are negative
  final String bucket; // cash | card | transfer | kassa | debt | flow
  final Color color;
  final String chip;

  const _CalcRow({
    required this.key,
    required this.title,
    required this.meta,
    required this.amount,
    required this.bucket,
    required this.color,
    required this.chip,
  });
}

Future<void> showSelectionSumSheet(
  BuildContext context, {
  required StatusSummary summary,
  required HisobchiApiClient api,
  CalcSource initial = CalcSource.nakladnoy,
}) {
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    builder: (ctx) => SelectionSumSheet(
      summary: summary,
      api: api,
      initial: initial,
    ),
  );
}

class SelectionSumSheet extends StatefulWidget {
  final StatusSummary summary;
  final HisobchiApiClient api;
  final CalcSource initial;

  const SelectionSumSheet({
    super.key,
    required this.summary,
    required this.api,
    this.initial = CalcSource.nakladnoy,
  });

  @override
  State<SelectionSumSheet> createState() => _SelectionSumSheetState();
}

class _SelectionSumSheetState extends State<SelectionSumSheet> {
  late CalcSource _tab = widget.initial;
  final Map<String, _CalcRow> _selected = {};
  List<NakladnoyItem>? _debts;
  String? _debtsError;

  static const _tabs = [
    (CalcSource.nakladnoy, 'Nakladnoy'),
    (CalcSource.debts, 'Qarzlar'),
    (CalcSource.given, 'Berilgan'),
    (CalcSource.kassa, 'Kassa'),
  ];

  @override
  void initState() {
    super.initState();
    _loadDebts();
  }

  Future<void> _loadDebts() async {
    try {
      final list = await widget.api.getUnpaidDebts();
      if (mounted) setState(() => _debts = list);
    } catch (e) {
      if (mounted) setState(() => _debtsError = e.toString());
    }
  }

  _CalcRow _nakRow(String prefix, NakladnoyItem n) {
    final bucket = n.isDebt
        ? 'debt'
        : (n.isSettledLaterDebt ? 'paid_later' : n.paymentMethod);
    final origin = n.isSettledLaterDebt
        ? (n.paidOnDate != null && n.paidOnDate!.isNotEmpty
            ? " · ${shortDayLabel(n.paidOnDate!)} da to'landi"
            : " · keyin to'landi")
        : (n.isOldDebtPayment
            ? ' · ${shortDayLabel(n.originDate!, reportDate: widget.summary.reportDate)} qarzi'
            : '');
    final dayPart = prefix == 'q' && (n.reportDate ?? '').isNotEmpty
        ? '${shortDayLabel(n.reportDate!)} dan · '
        : '';
    return _CalcRow(
      key: '$prefix:${n.id}',
      title: n.supplierName.isEmpty ? n.displayNum : n.supplierName,
      meta: '$dayPart${n.displayNum} · ${n.timeHm}$origin',
      amount: n.amount,
      bucket: bucket,
      color: n.isSettledLaterDebt
          ? AppTokens.brandOrchid
          : _methodColor(n.paymentMethod, n.isDebt),
      chip: n.isDebt
          ? 'Qarz'
          : (n.isSettledLaterDebt
              ? (n.paidOnDate != null && n.paidOnDate!.isNotEmpty
                  ? 'Qarz · ${shortDayLabel(n.paidOnDate!)}'
                  : 'Qarz edi')
              : _methodLabel(n.paymentMethod)),
    );
  }

  static const Map<String, (String, double, Color)> _txInfo = {
    'main': ('Olingan pul', 1, AppTokens.cashGreen),
    'main_return': ('Pul qaytarildi', -1, AppTokens.dangerRed),
    'kassa_debt': ('Kassadan qarz', 1, AppTokens.cardBlue),
    'kassa_repay': ('Kassaga qaytarildi', -1, AppTokens.dangerRed),
    'expense': ('Xarajat', -1, AppTokens.transferPurple),
  };

  List<_CalcRow> _rowsFor(CalcSource src) {
    final s = widget.summary;
    switch (src) {
      case CalcSource.nakladnoy:
        return [
          for (final n in s.nakladnoys.reversed) _nakRow('n', n),
        ];
      case CalcSource.debts:
        return [for (final n in _debts ?? const <NakladnoyItem>[]) _nakRow('q', n)];
      case CalcSource.given:
        return [
          for (final n in s.nakladnoys.reversed)
            if (!n.isDebt && !n.isSettledLaterDebt && n.paymentMethod == 'cash')
              _nakRow('g', n),
          for (final t in s.cashTransactions)
            if (t.sourceType == 'expense')
              _CalcRow(
                key: 'gx:${t.id}',
                title: t.note.isEmpty ? 'Xarajat' : 'Xarajat: ${t.note}',
                meta: t.timeHm,
                amount: t.amount,
                bucket: 'cash',
                color: AppTokens.transferPurple,
                chip: 'Xarajat',
              ),
        ];
      case CalcSource.kassa:
        return [
          if (s.openingBalance != 0)
            _CalcRow(
              key: 'k:opening',
              title: 'Kechadan qoldiq',
              meta: 'Smena boshida',
              amount: s.openingBalance,
              bucket: 'flow',
              color: AppTokens.cashGreen,
              chip: 'Kirim',
            ),
          for (final t in s.cashTransactions)
            () {
              final info = _txInfo[t.sourceType] ??
                  ('Kassa amali', 1.0, AppTokens.brand);
              return _CalcRow(
                key: 'k:${t.id}',
                title: info.$1,
                meta: [t.timeHm, if (t.note.isNotEmpty) t.note].join(' · '),
                amount: t.amount * info.$2,
                bucket: 'flow',
                color: info.$3,
                chip: info.$2 > 0 ? 'Kirim' : 'Chiqim',
              );
            }(),
        ];
    }
  }

  double get _total => _selected.values.fold(0, (a, r) => a + r.amount);

  double _bucketSum(String b) => _selected.values
      .where((r) => r.bucket == b)
      .fold(0, (a, r) => a + r.amount);

  void _toggle(_CalcRow r) {
    HapticFeedback.selectionClick();
    setState(() {
      if (_selected.remove(r.key) == null) _selected[r.key] = r;
    });
  }

  Future<void> _copy() async {
    final lines = [
      for (final r in _selected.values) '${r.title}: ${formatUzs(r.amount)}',
      'Jami (${_selected.length} ta): ${formatUzs(_total)}',
    ];
    await Clipboard.setData(ClipboardData(text: lines.join('\n')));
    if (!mounted) return;
    ScaffoldMessenger.maybeOf(context)?.showSnackBar(
      const SnackBar(content: Text('Natija nusxalandi')),
    );
  }

  @override
  Widget build(BuildContext context) {
    final rows = _rowsFor(_tab);
    final secondary = textSecondaryOf(context);
    final isDark = isDarkCtx(context);
    final selectedHere = rows.where((r) => _selected.containsKey(r.key)).length;

    return DraggableScrollableSheet(
      expand: false,
      initialChildSize: 0.92,
      minChildSize: 0.5,
      maxChildSize: 0.97,
      builder: (ctx, scrollCtrl) => Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 8, 4),
            child: Row(
              children: [
                const Figma3DIconBadge(
                  asset: Figma3DIcons.calculator,
                  size: 32,
                  fallbackIcon: Icons.calculate_rounded,
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      const Text(
                        'Hisoblash rejimi',
                        style: TextStyle(
                            fontSize: 18, fontWeight: FontWeight.w900),
                      ),
                      Text(
                        "Belgilang — summa o'zi qo'shiladi",
                        style: TextStyle(fontSize: 12.5, color: secondary),
                      ),
                    ],
                  ),
                ),
                IconButton(
                  tooltip: 'Yopish',
                  icon: const Icon(Icons.close_rounded),
                  onPressed: () => Navigator.of(context).pop(),
                ),
              ],
            ),
          ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
            child: SegmentedButton<CalcSource>(
              showSelectedIcon: false,
              style: const ButtonStyle(
                visualDensity: VisualDensity.compact,
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              segments: [
                for (final t in _tabs)
                  ButtonSegment(
                    value: t.$1,
                    label: FittedBox(
                      fit: BoxFit.scaleDown,
                      child: Text(() {
                        final n = _selected.keys
                            .where((k) => _rowsFor(t.$1)
                                .any((r) => r.key == k))
                            .length;
                        return n > 0 ? '${t.$2} ($n)' : t.$2;
                      }()),
                    ),
                  ),
              ],
              selected: {_tab},
              onSelectionChanged: (v) => setState(() => _tab = v.first),
            ),
          ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16),
            child: Row(
              children: [
                TextButton.icon(
                  icon: const Icon(Icons.done_all_rounded, size: 18),
                  label: Text(selectedHere == rows.length && rows.isNotEmpty
                      ? 'Bo\'limni bekor qilish'
                      : 'Hammasini belgilash'),
                  onPressed: rows.isEmpty
                      ? null
                      : () => setState(() {
                            if (selectedHere == rows.length) {
                              for (final r in rows) {
                                _selected.remove(r.key);
                              }
                            } else {
                              for (final r in rows) {
                                _selected[r.key] = r;
                              }
                            }
                          }),
                ),
                const Spacer(),
                TextButton.icon(
                  icon: const Icon(Icons.clear_all_rounded, size: 18),
                  label: const Text('Tozalash'),
                  style: TextButton.styleFrom(
                      foregroundColor: AppTokens.dangerRed),
                  onPressed: _selected.isEmpty
                      ? null
                      : () => setState(_selected.clear),
                ),
              ],
            ),
          ),
          Expanded(
            child: _tab == CalcSource.debts && _debts == null
                ? Center(
                    child: _debtsError != null
                        ? Text(_debtsError!, textAlign: TextAlign.center)
                        : const CircularProgressIndicator(),
                  )
                : rows.isEmpty
                    ? Center(
                        child: Text(
                          "Bu bo'limda yozuv yo'q",
                          style: TextStyle(color: secondary),
                        ),
                      )
                    : ListView.separated(
                        controller: scrollCtrl,
                        padding: const EdgeInsets.fromLTRB(16, 4, 16, 12),
                        itemCount: rows.length,
                        separatorBuilder: (_, __) => const SizedBox(height: 8),
                        itemBuilder: (_, i) => _rowTile(context, rows[i]),
                      ),
          ),
          _sumBar(context, isDark),
        ],
      ),
    );
  }

  Widget _rowTile(BuildContext context, _CalcRow r) {
    final on = _selected.containsKey(r.key);
    final (chipFg, chipBg, _) = AppTokens.semanticSurface(context, r.color);
    final (selFg, selBg, selBorder) =
        AppTokens.semanticSurface(context, AppTokens.brand);
    final borderColor = on
        ? selBorder
        : (isDarkCtx(context)
            ? AppTokens.cardBorderDark
            : AppTokens.cardBorderLight);
    return Material(
      color: on ? selBg : Theme.of(context).cardColor,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(color: borderColor, width: on ? 2 : 1),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(14),
        onTap: () => _toggle(r),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          child: Row(
            children: [
              Icon(
                on
                    ? Icons.check_box_rounded
                    : Icons.check_box_outline_blank_rounded,
                color: on ? selFg : textSecondaryOf(context),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      r.title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                          fontSize: 14.5, fontWeight: FontWeight.w800),
                    ),
                    Text(
                      r.meta,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                          fontSize: 12.5, color: textSecondaryOf(context)),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              Column(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Text(
                    formatUzs(r.amount),
                    style: const TextStyle(
                      fontSize: 14.5,
                      fontWeight: FontWeight.w900,
                      fontFeatures: AppTokens.tabularNums,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Container(
                    padding:
                        const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                    decoration: BoxDecoration(
                      color: chipBg,
                      borderRadius: BorderRadius.circular(99),
                    ),
                    child: Text(
                      r.chip,
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w800,
                        color: chipFg,
                      ),
                    ),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _sumBar(BuildContext context, bool isDark) {
    final splits = <(String, double)>[
      ('Naqd', _bucketSum('cash')),
      ('Karta', _bucketSum('card')),
      ("O'tkazma", _bucketSum('transfer')),
      ('Qarz', _bucketSum('debt')),
      if (_bucketSum('kassa') != 0) ('Kassa', _bucketSum('kassa')),
      if (_selected.values.any((r) => r.bucket == 'flow'))
        ('Kassa amallari', _bucketSum('flow')),
    ];
    return Container(
      padding: EdgeInsets.fromLTRB(
          16, 14, 16, 14 + MediaQuery.of(context).padding.bottom),
      decoration: const BoxDecoration(
        color: AppTokens.navyDark,
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              Expanded(
                child: Text(
                  _selected.isEmpty
                      ? 'Hech narsa tanlanmagan'
                      : '${_selected.length} ta tanlandi',
                  style: const TextStyle(
                      fontSize: 13.5, color: AppTokens.textSecondaryDark),
                ),
              ),
              Text(
                formatUzs(_total),
                style: const TextStyle(
                  fontSize: 28,
                  fontWeight: FontWeight.w900,
                  color: Colors.white,
                  fontFeatures: AppTokens.tabularNums,
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              for (final sp in splits)
                Container(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                  decoration: BoxDecoration(
                    color: AppTokens.cardDark,
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Text(
                    '${sp.$1}: ${formatUzs(sp.$2)}',
                    style: const TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w700,
                      color: Colors.white,
                      fontFeatures: AppTokens.tabularNums,
                    ),
                  ),
                ),
            ],
          ),
          const SizedBox(height: 10),
          FilledButton.icon(
            onPressed: _selected.isEmpty ? null : _copy,
            icon: const Icon(Icons.copy_rounded),
            label: const Text('Natijani nusxalash'),
          ),
        ],
      ),
    );
  }
}
