// Dashboard "Oxirgi amallar": the last few things done in the shift
// (nakladnoys, debt payments, cash operations), newest first, with who did it.

import 'package:flutter/material.dart';

import 'api_client.dart';
import 'theme.dart';

enum RecentKind { nakladnoy, debtTaken, debtPaid, cashIn, cashOut, supplierReturn }

class RecentAction {
  final RecentKind kind;
  final String at; // 'YYYY-MM-DD HH:MM'
  final String title;
  final String detail;
  final String? who;
  final double amount;
  final NakladnoyItem? nakladnoy;
  final CashTxItem? cashTx;
  final SupplierReturnItem? supplierReturn;
  final int order;

  const RecentAction({
    required this.kind,
    required this.at,
    required this.title,
    required this.detail,
    required this.amount,
    required this.order,
    this.who,
    this.nakladnoy,
    this.cashTx,
    this.supplierReturn,
  });

  String get timeHm => at.length >= 16 ? at.substring(11, 16) : at;
}

const _cashTitles = <String, String>{
  'main': 'Pul oldim',
  'main_return': 'Pul oldim qaytarish',
  'kassa_debt': 'Kassadan qarz',
  'kassa_repay': 'Kassaga qaytarish',
  'expense': 'Xarajat',
};

const _methodTitles = <String, String>{
  'card': 'karta',
  'transfer': "o'tkazma",
  'kassa': 'kassa',
};

String _dayMonth(String iso) {
  final d = DateTime.tryParse(iso);
  if (d == null) return iso;
  return '${d.day.toString().padLeft(2, '0')}.${d.month.toString().padLeft(2, '0')}';
}

/// Merge the shift's nakladnoys and cash operations into one newest-first list.
List<RecentAction> buildRecentActions(StatusSummary s, {int limit = 5}) {
  final out = <RecentAction>[];
  for (final n in s.nakladnoys) {
    if (n.isOldDebtPayment) {
      out.add(RecentAction(
        kind: RecentKind.debtPaid,
        at: n.paidAt ?? n.createdAt,
        title: "Qarz to'landi — ${n.supplierName}",
        detail: '${_dayMonth(n.originDate!)} qarzi',
        who: n.paidByName ?? n.createdByName,
        amount: n.amount,
        nakladnoy: n,
        order: n.id,
      ));
    } else if (n.isSettledLaterDebt) {
      final pd = n.paidOnDate != null && n.paidOnDate!.isNotEmpty
          ? _dayMonth(n.paidOnDate!)
          : '';
      out.add(RecentAction(
        kind: RecentKind.debtTaken,
        at: n.createdAt,
        title: 'Nakladnoy — ${n.supplierName}',
        detail: pd.isNotEmpty ? "qarz edi · $pd to'landi" : "qarz edi · to'landi",
        who: n.createdByName,
        amount: n.amount,
        nakladnoy: n,
        order: n.id,
      ));
    } else {
      final method = _methodTitles[n.paymentMethod];
      out.add(RecentAction(
        kind: n.isDebt ? RecentKind.debtTaken : RecentKind.nakladnoy,
        at: n.createdAt,
        title: 'Nakladnoy — ${n.supplierName}',
        detail: n.isDebt ? 'qarzga' : (method ?? 'naqd'),
        who: n.createdByName,
        amount: n.amount,
        nakladnoy: n,
        order: n.id,
      ));
    }
  }
  for (final t in s.cashTransactions) {
    final isIn = t.sourceType == 'main' || t.sourceType == 'kassa_debt';
    out.add(RecentAction(
      kind: isIn ? RecentKind.cashIn : RecentKind.cashOut,
      at: t.createdAt,
      title: _cashTitles[t.sourceType] ?? t.sourceType,
      detail: t.note,
      who: t.createdByName,
      amount: t.amount,
      cashTx: t,
      order: t.id,
    ));
  }
  for (final sr in s.supplierReturns) {
    final parts = <String>[
      sr.methodLabel,
      if (sr.isNakladnoyMode) 'nakladnoy',
      if (sr.note.isNotEmpty) sr.note,
    ];
    out.add(RecentAction(
      kind: RecentKind.supplierReturn,
      at: sr.createdAt,
      title: 'Vozvrat — ${sr.supplierName}',
      detail: parts.join(' · '),
      who: sr.createdByName,
      amount: sr.amount,
      supplierReturn: sr,
      order: sr.id,
    ));
  }
  out.sort((a, b) {
    final c = b.at.compareTo(a.at);
    return c != 0 ? c : b.order.compareTo(a.order);
  });
  return out.take(limit).toList();
}

class RecentActionsCard extends StatelessWidget {
  final StatusSummary summary;
  final void Function(NakladnoyItem item)? onTapNakladnoy;
  final void Function(CashTxItem tx)? onTapCashTx;
  final void Function(SupplierReturnItem sr)? onTapSupplierReturn;
  final VoidCallback? onOpenAll;

  const RecentActionsCard({
    super.key,
    required this.summary,
    this.onTapNakladnoy,
    this.onTapCashTx,
    this.onTapSupplierReturn,
    this.onOpenAll,
  });

  @override
  Widget build(BuildContext context) {
    final items = buildRecentActions(summary);
    final secondary = textSecondaryOf(context);

    return Card(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 14, 10, 8),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                const Figma3DIconBadge(
                  asset: Figma3DIcons.hourglass,
                  size: 28,
                  fallbackIcon: Icons.history_rounded,
                ),
                const SizedBox(width: 8),
                const Expanded(
                  child: Text(
                    'Oxirgi amallar',
                    style:
                        TextStyle(fontSize: 16, fontWeight: FontWeight.w900),
                  ),
                ),
                if (onOpenAll != null)
                  TextButton(
                    onPressed: onOpenAll,
                    child: const Text('Barchasi'),
                  ),
              ],
            ),
            if (items.isEmpty)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 14),
                child: Text(
                  "Bu smenada hali amal yo'q.",
                  textAlign: TextAlign.center,
                  style: TextStyle(color: secondary),
                ),
              )
            else
              for (final a in items) _row(context, a, secondary),
          ],
        ),
      ),
    );
  }

  Widget _row(BuildContext context, RecentAction a, Color secondary) {
    final (Color base, IconData icon, String sign) = switch (a.kind) {
      RecentKind.nakladnoy => (AppTokens.brand, Icons.receipt_long_rounded, '−'),
      RecentKind.debtTaken =>
        (AppTokens.debtAmber, Icons.bookmark_added_rounded, ''),
      RecentKind.debtPaid => (AppTokens.debtAmber, Icons.payments_rounded, '−'),
      RecentKind.cashIn => (AppTokens.cashGreen, Icons.add_card_rounded, '+'),
      RecentKind.cashOut => (AppTokens.dangerRed, Icons.north_east_rounded, '−'),
      RecentKind.supplierReturn =>
        (AppTokens.cashGreen, Icons.assignment_return_rounded, '+'),
    };
    final (fg, bg, _) = AppTokens.semanticSurface(context, base);
    final sub = [
      a.timeHm,
      if (a.detail.isNotEmpty) a.detail,
      if (a.who != null && a.who!.isNotEmpty) a.who!,
    ].join(' • ');
    final VoidCallback? onTap = a.nakladnoy != null
        ? (onTapNakladnoy == null ? null : () => onTapNakladnoy!(a.nakladnoy!))
        : (a.cashTx != null && onTapCashTx != null
            ? () => onTapCashTx!(a.cashTx!)
            : (a.supplierReturn != null && onTapSupplierReturn != null
                ? () => onTapSupplierReturn!(a.supplierReturn!)
                : null));

    return InkWell(
      borderRadius: BorderRadius.circular(12),
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 7),
        child: Row(
          children: [
            Container(
              width: 34,
              height: 34,
              decoration: BoxDecoration(
                color: bg,
                borderRadius: BorderRadius.circular(10),
              ),
              child: Icon(icon, size: 17, color: fg),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    a.title,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                        fontSize: 13.5, fontWeight: FontWeight.w800),
                  ),
                  const SizedBox(height: 1),
                  Text(
                    sub,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 11.5,
                      fontWeight: FontWeight.w600,
                      color: secondary,
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(width: 8),
            Text(
              '$sign${formatUzs(a.amount)}',
              style: TextStyle(
                fontSize: 13.5,
                fontWeight: FontWeight.w900,
                color: fg,
                fontFeatures: AppTokens.tabularNums,
              ),
            ),
            const SizedBox(width: 6),
          ],
        ),
      ),
    );
  }
}
