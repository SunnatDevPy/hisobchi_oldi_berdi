// Confirmation before closing a shift. Shows expected vs counted cash; when the
// server flags a problem (negative expected cash, big difference) it lists the
// warnings and who handled cash, and needs an explicit "close anyway".

import 'package:flutter/material.dart';

import 'theme.dart';

class CloseDayDecision {
  final bool confirmedRisk;
  const CloseDayDecision({required this.confirmedRisk});
}

double _d(Object? v) => v is num ? v.toDouble() : 0.0;

/// Returns null when the user backs out.
Future<CloseDayDecision?> showCloseDayCheckDialog(
  BuildContext context,
  Map<String, dynamic> preview,
) {
  return showDialog<CloseDayDecision>(
    context: context,
    builder: (ctx) => CloseDayCheckDialog(preview: preview),
  );
}

class CloseDayCheckDialog extends StatelessWidget {
  final Map<String, dynamic> preview;

  const CloseDayCheckDialog({super.key, required this.preview});

  @override
  Widget build(BuildContext context) {
    final warnings = ((preview['warnings'] as List?) ?? const [])
        .map((e) => e.toString())
        .toList();
    final staff = ((preview['staff'] as List?) ?? const [])
        .whereType<Map>()
        .map((e) => e.cast<String, dynamic>())
        .toList();
    final expected = _d(preview['expected_cash']);
    final counted = _d(preview['actual_counted_cash']);
    final diff = _d(preview['difference']);
    final risky = warnings.isNotEmpty;
    final secondary = textSecondaryOf(context);

    Color diffColor = AppTokens.cashGreen;
    String diffText = "Farq yo'q (0)";
    if (diff.abs() >= 1) {
      diffColor = diff < 0 ? AppTokens.dangerRed : AppTokens.cardBlue;
      diffText = diff < 0
          ? 'Kamomad: −${formatUzs(diff.abs())}'
          : 'Ortiqcha: +${formatUzs(diff)}';
    }

    Widget kv(String k, String v, {Color? color, bool bold = false}) => Padding(
          padding: const EdgeInsets.symmetric(vertical: 3),
          child: Row(
            children: [
              Expanded(
                child: Text(k,
                    style: TextStyle(fontSize: 13.5, color: secondary)),
              ),
              Text(
                v,
                style: TextStyle(
                  fontSize: 14,
                  fontWeight: bold ? FontWeight.w900 : FontWeight.w700,
                  color: color,
                  fontFeatures: AppTokens.tabularNums,
                ),
              ),
            ],
          ),
        );

    return AlertDialog(
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
      title: Row(
        children: [
          Icon(
            risky ? Icons.warning_amber_rounded : Icons.lock_clock_rounded,
            color: risky ? AppTokens.dangerRed : AppTokens.brand,
            size: 26,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              risky ? 'Diqqat: tekshiring!' : 'Smenani yopasizmi?',
              style:
                  const TextStyle(fontSize: 17.5, fontWeight: FontWeight.w900),
            ),
          ),
        ],
      ),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            kv("Qolishi kerak", formatUzs(expected, withCurrency: true),
                color: expected < 0 ? AppTokens.dangerRed : null),
            kv('Sanalgan', formatUzs(counted, withCurrency: true)),
            kv('Farq', diffText, color: diffColor, bold: true),
            if (risky) ...[
              const SizedBox(height: 10),
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: AppTokens.dangerRed.withValues(alpha: 0.08),
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(
                      color: AppTokens.dangerRed.withValues(alpha: 0.35)),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    for (final w in warnings)
                      Padding(
                        padding: const EdgeInsets.symmetric(vertical: 2),
                        child: Text('• $w',
                            style: const TextStyle(
                                fontSize: 13, height: 1.35)),
                      ),
                  ],
                ),
              ),
            ],
            if (diff.abs() >= 1 && staff.isNotEmpty) ...[
              const SizedBox(height: 12),
              const Text('Smenada kim nima kiritdi',
                  style:
                      TextStyle(fontSize: 13.5, fontWeight: FontWeight.w900)),
              const SizedBox(height: 4),
              for (final r in staff)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 2),
                  child: Text(
                    _staffLine(r),
                    style: TextStyle(fontSize: 12.5, color: secondary),
                  ),
                ),
            ],
            const SizedBox(height: 10),
            Text(
              risky
                  ? "Smena yopilgandan keyin farq arxivda shunday qoladi."
                  : "Qoldiq ertangi smenaga o'tadi.",
              style: TextStyle(fontSize: 12.5, color: secondary),
            ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: Text(risky ? "Orqaga, tuzataman" : 'Bekor qilish'),
        ),
        FilledButton(
          style: FilledButton.styleFrom(
            backgroundColor: risky ? AppTokens.dangerRed : null,
            minimumSize: const Size(0, 42),
          ),
          onPressed: () =>
              Navigator.pop(context, CloseDayDecision(confirmedRisk: risky)),
          child: Text(risky ? 'Baribir yopish' : 'Ha, yopish'),
        ),
      ],
    );
  }

  static String _staffLine(Map<String, dynamic> r) {
    final parts = <String>[];
    final nc = (r['nakladnoy_count'] as num?)?.toInt() ?? 0;
    if (nc > 0) {
      parts.add('$nc ta nakladnoy (${formatUzs(_d(r['nakladnoy_total']))})');
    }
    final cin = _d(r['cash_in']);
    final cout = _d(r['cash_out']);
    if (cin > 0) parts.add('kirim +${formatUzs(cin)}');
    if (cout > 0) parts.add('chiqim −${formatUzs(cout)}');
    return '👤 ${r['name']}: ${parts.isEmpty ? '—' : parts.join(', ')}';
  }
}
