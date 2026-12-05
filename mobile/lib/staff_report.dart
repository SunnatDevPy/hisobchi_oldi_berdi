// "Hodimlar hisoboti": who sent nakladnoys, who paid debts, who entered cash
// operations. Admin only; opened from the Smena tab.

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'api_client.dart';
import 'theme.dart';

const _periods = <String, String>{
  'today': 'Bugun',
  'yesterday': 'Kecha',
  '7': '7 kun',
  'month': 'Shu oy',
};

const _methodLabels = <String, String>{
  'cash': 'Naqd',
  'card': 'Karta',
  'transfer': "O'tkazma",
  'debt': 'Qarzga',
};

const _cashLabels = <String, String>{
  'main': 'Pul oldim',
  'main_return': 'Qaytarish',
  'kassa_debt': 'Kassadan qarz',
  'kassa_repay': 'Kassaga qaytardi',
  'expense': 'Xarajat',
};

double _num(Object? v) => v is num ? v.toDouble() : 0.0;
int _int(Object? v) => v is num ? v.toInt() : 0;

class StaffReportEntryCard extends StatelessWidget {
  final HisobchiApiClient api;

  const StaffReportEntryCard({super.key, required this.api});

  @override
  Widget build(BuildContext context) {
    return Card(
      child: InkWell(
        borderRadius: BorderRadius.circular(20),
        onTap: () {
          HapticFeedback.selectionClick();
          showStaffReportSheet(context, api: api);
        },
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 14),
          child: Row(
            children: [
              const Figma3DIconBadge(
                asset: Figma3DIcons.briefcase,
                size: 30,
                fallbackIcon: Icons.groups_rounded,
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      'Hodimlar hisoboti',
                      style: TextStyle(
                          fontSize: 15.5, fontWeight: FontWeight.w900),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      "Kim nakladnoy yubordi, qarz to'ladi, pul kiritdi",
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: textSecondaryOf(context),
                      ),
                    ),
                  ],
                ),
              ),
              Icon(Icons.chevron_right_rounded,
                  color: textSecondaryOf(context)),
            ],
          ),
        ),
      ),
    );
  }
}

Future<void> showStaffReportSheet(
  BuildContext context, {
  required HisobchiApiClient api,
}) {
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    builder: (ctx) => StaffReportSheet(api: api),
  );
}

class StaffReportSheet extends StatefulWidget {
  final HisobchiApiClient api;

  /// Optional loader override (tests).
  final Future<Map<String, dynamic>> Function(String preset)? loader;

  const StaffReportSheet({super.key, required this.api, this.loader});

  @override
  State<StaffReportSheet> createState() => _StaffReportSheetState();
}

class _StaffReportSheetState extends State<StaffReportSheet> {
  String _preset = 'today';
  Map<String, dynamic>? _data;
  String? _error;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    final preset = _preset;
    try {
      final d = await (widget.loader?.call(preset) ??
          widget.api.getStaffReport(preset: preset));
      if (!mounted || preset != _preset) return;
      setState(() {
        _data = d;
        _loading = false;
      });
    } catch (e) {
      if (!mounted || preset != _preset) return;
      setState(() {
        _error = e.toString();
        _loading = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final staff = ((_data?['staff'] as List?) ?? const [])
        .whereType<Map>()
        .map((e) => e.cast<String, dynamic>())
        .toList();
    final totals = (_data?['totals'] as Map?)?.cast<String, dynamic>();

    return DraggableScrollableSheet(
      expand: false,
      initialChildSize: 0.85,
      minChildSize: 0.4,
      maxChildSize: 0.95,
      builder: (ctx, scroll) => ListView(
        controller: scroll,
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
        children: [
          Row(
            children: [
              const Figma3DIconBadge(
                asset: Figma3DIcons.briefcase,
                size: 30,
                fallbackIcon: Icons.groups_rounded,
              ),
              const SizedBox(width: 8),
              const Expanded(
                child: Text(
                  'Hodimlar hisoboti',
                  style: TextStyle(fontSize: 18, fontWeight: FontWeight.w900),
                ),
              ),
              IconButton(
                tooltip: 'Yangilash',
                onPressed: _loading ? null : _load,
                icon: const Icon(Icons.refresh_rounded),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            children: [
              for (final e in _periods.entries)
                ChoiceChip(
                  label: Text(e.value),
                  selected: _preset == e.key,
                  onSelected: (_) {
                    if (_preset == e.key) return;
                    setState(() => _preset = e.key);
                    _load();
                  },
                ),
            ],
          ),
          const SizedBox(height: 12),
          if (_loading)
            const Padding(
              padding: EdgeInsets.all(32),
              child: Center(child: CircularProgressIndicator()),
            )
          else if (_error != null)
            Padding(
              padding: const EdgeInsets.all(24),
              child: Text(
                "Yuklab bo'lmadi: $_error",
                textAlign: TextAlign.center,
                style: const TextStyle(color: AppTokens.dangerRed),
              ),
            )
          else if (staff.isEmpty)
            Padding(
              padding: const EdgeInsets.all(32),
              child: Text(
                "Bu davrda hech qanday amal yo'q.",
                textAlign: TextAlign.center,
                style: TextStyle(color: textSecondaryOf(context)),
              ),
            )
          else ...[
            if (totals != null) _TotalsStrip(totals: totals),
            const SizedBox(height: 10),
            for (final r in staff) ...[
              _StaffCard(row: r),
              const SizedBox(height: 10),
            ],
          ],
        ],
      ),
    );
  }
}

class _TotalsStrip extends StatelessWidget {
  final Map<String, dynamic> totals;

  const _TotalsStrip({required this.totals});

  @override
  Widget build(BuildContext context) {
    final (fg, bg, border) =
        AppTokens.semanticSurface(context, AppTokens.brand);
    Widget cell(String label, int count, double total) => Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(label,
                  style: TextStyle(
                      fontSize: 11.5,
                      fontWeight: FontWeight.w700,
                      color: textSecondaryOf(context))),
              const SizedBox(height: 2),
              Text(
                formatUzs(total),
                style: TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w900,
                  color: fg,
                  fontFeatures: AppTokens.tabularNums,
                ),
              ),
              Text('$count ta',
                  style: TextStyle(
                      fontSize: 11.5, color: textSecondaryOf(context))),
            ],
          ),
        );
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: border),
      ),
      child: Row(
        children: [
          cell('Nakladnoylar', _int(totals['nakladnoy_count']),
              _num(totals['nakladnoy_total'])),
          cell("Qarz to'lovlari", _int(totals['debts_paid_count']),
              _num(totals['debts_paid_total'])),
        ],
      ),
    );
  }
}

class _StaffCard extends StatelessWidget {
  final Map<String, dynamic> row;

  const _StaffCard({required this.row});

  @override
  Widget build(BuildContext context) {
    final secondary = textSecondaryOf(context);
    final name = (row['name'] ?? '').toString();
    final role = (row['role'] ?? '').toString();
    final roleLabel = switch (role) {
      'admin' => 'Admin',
      'kassir' => 'Kassir',
      'viewer' => "Ko'ruvchi",
      _ => '',
    };
    final byMethod = (row['by_method'] as Map?)?.cast<String, dynamic>() ?? {};
    final cashOps = (row['cash_ops'] as Map?)?.cast<String, dynamic>() ?? {};
    final lines = <Widget>[];

    Widget line(IconData icon, Color color, String label, int count,
            double total, {String? hint}) =>
        Padding(
          padding: const EdgeInsets.only(top: 6),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Icon(icon, size: 17, color: color),
              const SizedBox(width: 8),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('$label • $count ta',
                        style: const TextStyle(
                            fontSize: 13, fontWeight: FontWeight.w700)),
                    if (hint != null && hint.isNotEmpty)
                      Text(hint,
                          style: TextStyle(fontSize: 11.5, color: secondary)),
                  ],
                ),
              ),
              Text(
                formatUzs(total),
                style: const TextStyle(
                  fontSize: 13.5,
                  fontWeight: FontWeight.w900,
                  fontFeatures: AppTokens.tabularNums,
                ),
              ),
            ],
          ),
        );

    final nakCount = _int(row['nakladnoy_count']);
    if (nakCount > 0) {
      final parts = <String>[];
      for (final e in _methodLabels.entries) {
        final m = (byMethod[e.key] as Map?)?.cast<String, dynamic>();
        final c = _int(m?['count']);
        if (c > 0) parts.add('${e.value} $c');
      }
      lines.add(line(Icons.receipt_long_rounded, AppTokens.brand,
          'Nakladnoy yubordi', nakCount, _num(row['nakladnoy_total']),
          hint: parts.join(' · ')));
    }
    final paidCount = _int(row['debts_paid_count']);
    if (paidCount > 0) {
      lines.add(line(Icons.payments_rounded, AppTokens.debtAmber,
          "Qarz to'ladi", paidCount, _num(row['debts_paid_total'])));
    }
    for (final e in _cashLabels.entries) {
      final op = (cashOps[e.key] as Map?)?.cast<String, dynamic>();
      final c = _int(op?['count']);
      if (c > 0) {
        lines.add(line(Icons.account_balance_wallet_rounded,
            AppTokens.cashGreen, e.value, c, _num(op?['total'])));
      }
    }
    final last = (row['last_activity'] ?? '').toString();

    return Card(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 12, 14, 12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                const Icon(Icons.person_rounded, size: 20),
                const SizedBox(width: 6),
                Expanded(
                  child: Text(
                    name,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                        fontSize: 15, fontWeight: FontWeight.w900),
                  ),
                ),
                if (roleLabel.isNotEmpty)
                  Text(roleLabel,
                      style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                          color: secondary)),
              ],
            ),
            ...lines,
            if (last.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text('Oxirgi amal: $last',
                    style: TextStyle(fontSize: 11.5, color: secondary)),
              ),
          ],
        ),
      ),
    );
  }
}
