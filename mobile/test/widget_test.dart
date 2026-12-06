import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:hisobchi_app/api_client.dart';
import 'package:hisobchi_app/close_check.dart';
import 'package:hisobchi_app/recent_actions.dart';
import 'package:hisobchi_app/custom_camera.dart';
import 'package:hisobchi_app/main.dart';
import 'package:hisobchi_app/offline_sync.dart';
import 'package:hisobchi_app/security.dart';
import 'package:hisobchi_app/shift_breakdown.dart';
import 'package:hisobchi_app/staff_report.dart';
import 'package:hisobchi_app/theme.dart';
import 'package:hisobchi_app/widgets.dart';
import 'package:hisobchi_app/widgets_3d.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:image/image.dart' as img;
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  test('formatUzs and parseUzsInput handle Uzbek amounts properly', () {
    expect(formatUzs(1554000, withCurrency: true), "1 554 000 so'm");
    expect(formatUzs(0), '0');
    expect(parseUzsInput('1 554 000'), 1554000);
    expect(parseUzsInput('260000'), 260000);
    expect(UzsAmountInputFormatter.formatDigits('1554000'), '1 554 000');
  });

  test('findLocalSimilarSuppliers matches Cyrillic and cursive Ittin to Ummun',
      () {
    final suppliers = ['Coca Cola', 'Ummun', 'ISMAT KEPAK NON', 'Non Oka'];
    final fromCyr = findLocalSimilarSuppliers('Иттин', suppliers);
    expect(fromCyr, contains('Ummun'));
    expect(fromCyr.first, 'Ummun');

    final fromLat = findLocalSimilarSuppliers('Ittin', suppliers);
    expect(fromLat.first, 'Ummun');

    final fromPhonetic = findLocalSimilarSuppliers('Уммун', suppliers);
    expect(fromPhonetic.first, 'Ummun');
  });

  testWidgets('LoginScreen renders instructions and 8-digit code input',
      (WidgetTester tester) async {
    final api = HisobchiApiClient(baseUrl: 'https://hisobchi.domen.uz');
    await tester.pumpWidget(HisobchiApp(apiOverride: api));
    await tester.pumpAndSettle();

    expect(find.text('Hisobchi Mobil'), findsOneWidget);
    expect(find.text('Ilovaga kirish'), findsOneWidget);
    expect(find.text('Telegramdan parol (kod) olish'), findsOneWidget);
    expect(find.byIcon(Icons.content_paste_rounded), findsOneWidget);
    expect(find.textContaining('8 xonali kirish kodi'), findsOneWidget);
  });

  testWidgets('sheetMaxHeight adapts cleanly for 3-button bar, full screen, and keyboard',
      (WidgetTester tester) async {
    Future<double> measureWith({
      required Size size,
      required EdgeInsets viewPadding,
      EdgeInsets viewInsets = EdgeInsets.zero,
      double fraction = 0.92,
    }) async {
      late double result;
      await tester.pumpWidget(
        MaterialApp(
          home: MediaQuery(
            data: MediaQueryData(
              size: size,
              viewPadding: viewPadding,
              padding: viewPadding,
              viewInsets: viewInsets,
            ),
            child: Builder(
              builder: (ctx) {
                result = sheetMaxHeight(ctx, fraction: fraction);
                return const SizedBox.shrink();
              },
            ),
          ),
        ),
      );
      return result;
    }

    const screenSize = Size(400, 800);
    // 1. Phone WITH 3-button Android home bar (48dp bottom viewPadding)
    final withHomeBar = await measureWith(
      size: screenSize,
      viewPadding: const EdgeInsets.only(top: 28, bottom: 48),
    );
    expect(withHomeBar, lessThanOrEqualTo(676.0));
    expect(withHomeBar, equals(676.0));

    // 2. Phone WITHOUT bottom bar (0dp bottom viewPadding)
    final withoutBar = await measureWith(
      size: screenSize,
      viewPadding: const EdgeInsets.only(top: 28, bottom: 0),
    );
    expect(withoutBar, lessThanOrEqualTo(724.0));
    expect(withoutBar - withHomeBar, equals(48.0));

    // 3. Soft keyboard open (300dp viewInsets.bottom) shrinks height safely
    final withKeyboard = await measureWith(
      size: screenSize,
      viewPadding: const EdgeInsets.only(top: 28, bottom: 48),
      viewInsets: const EdgeInsets.only(bottom: 300),
    );
    expect(withKeyboard, equals(376.0));
    expect(withKeyboard, lessThan(withHomeBar));
  });

  testWidgets('HisobchiAnimatedLoadingScreen and DashboardLoadingSkeleton render cleanly',
      (WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: const Scaffold(
          body: HisobchiAnimatedLoadingScreen(
            subtitle: 'Ilova tayyorlanmoqda...',
          ),
        ),
      ),
    );
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('Hisobchi'), findsOneWidget);
    expect(find.text('Ilova tayyorlanmoqda...'), findsOneWidget);

    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: const Scaffold(body: DashboardLoadingSkeleton()),
      ),
    );
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.byType(DashboardLoadingSkeleton), findsOneWidget);
  });

  testWidgets('TactileScaleTap and showActionFeedbackBanner animate cleanly',
      (WidgetTester tester) async {
    var tapped = false;
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: Center(
            child: Builder(
              builder: (ctx) => TactileScaleTap(
                pressedScale: 0.92,
                child: FilledButton(
                  onPressed: () {
                    tapped = true;
                    showActionFeedbackBanner(ctx, 'Saqlandi!');
                  },
                  child: const Text('Bosing'),
                ),
              ),
            ),
          ),
        ),
      ),
    );

    final gesture = await tester.startGesture(
      tester.getCenter(find.text('Bosing')),
    );
    await tester.pump(const Duration(milliseconds: 90));
    final pressedScaleWidget = tester.widget<AnimatedScale>(
      find.descendant(
        of: find.byType(TactileScaleTap),
        matching: find.byType(AnimatedScale),
      ),
    );
    expect(pressedScaleWidget.scale, equals(0.92));

    await gesture.up();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 280));
    expect(tapped, isTrue);
    expect(find.text('Saqlandi!'), findsOneWidget);

    await tester.pump(const Duration(seconds: 3));
    await tester.pumpAndSettle();
    expect(find.text('Saqlandi!'), findsNothing);
  });

  testWidgets('AnimatedUzsNumber rolls upward from 1 and re-rolls on animSeed change',
      (WidgetTester tester) async {
    var seed = 0;
    late StateSetter hostSetState;

    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: Center(
            child: StatefulBuilder(
              builder: (context, setState) {
                hostSetState = setState;
                return AnimatedUzsNumber(
                  value: 150000,
                  withCurrency: true,
                  animSeed: seed,
                  duration: const Duration(milliseconds: 500),
                );
              },
            ),
          ),
        ),
      ),
    );

    // Frame 0 starts at 1 so'm
    expect(find.text("1 so'm"), findsOneWidget);

    // Midway should be strictly between 1 and 150 000
    await tester.pump(const Duration(milliseconds: 220));
    expect(find.text("1 so'm"), findsNothing);
    expect(find.text("150 000 so'm"), findsNothing);

    // Settled reaches full 150 000 so'm
    await tester.pumpAndSettle();
    expect(find.text("150 000 so'm"), findsOneWidget);

    // Incrementing animSeed replays the upward count even with identical value
    hostSetState(() => seed = 1);
    await tester.pump();
    expect(find.text("1 so'm"), findsOneWidget);
    await tester.pumpAndSettle();
    expect(find.text("150 000 so'm"), findsOneWidget);
  });

  testWidgets('PinLockScreen handles 2-step setup, mismatch, 1-step unlock, and PIN change',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1080, 2400);
    tester.view.devicePixelRatio = 2.0;
    addTearDown(() => tester.view.reset());

    Future<void> enterDigits(String digits) async {
      for (final ch in digits.split('')) {
        await tester.tap(find.text(ch).last);
        await tester.pump(const Duration(milliseconds: 40));
      }
      await tester.pumpAndSettle();
    }

    String? completedPin;
    bool? completedBio;

    // 1. Setup mode: requires entering PIN twice (mismatch resets back to step 1)
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: PinLockScreen(
          key: const ValueKey('test_pin_setup'),
          mode: PinScreenMode.setup,
          onCanUseBiometric: () async => false,
          onCompleted: (pin, bio) async {
            completedPin = pin;
            completedBio = bio;
          },
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text("PIN kod o'rnating"), findsOneWidget);

    await enterDigits('1234');
    expect(find.text('PIN kodni tasdiqlang'), findsOneWidget);

    // Wrong 2nd entry shows error and resets to step 1 without completing
    await enterDigits('9999');
    expect(find.text("PIN kodlar mos kelmadi. Boshidan kiriting."), findsOneWidget);
    expect(find.text("PIN kod o'rnating"), findsOneWidget);
    expect(completedPin, isNull);

    // Matching 2nd entry saves PIN
    await enterDigits('1234');
    expect(find.text('PIN kodni tasdiqlang'), findsOneWidget);
    await enterDigits('1234');
    expect(completedPin, equals('1234'));
    expect(completedBio, isFalse);

    // 2. Unlock mode: unlocks in 1 step
    completedPin = null;
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: PinLockScreen(
          key: const ValueKey('test_pin_unlock'),
          mode: PinScreenMode.unlock,
          expectedPin: '1234',
          biometricEnabled: false,
          onCanUseBiometric: () async => false,
          onCompleted: (pin, bio) async {
            completedPin = pin;
          },
        ),
      ),
    );
    await tester.pumpAndSettle();
    await enterDigits('0000');
    expect(completedPin, isNull);
    await enterDigits('1234');
    expect(completedPin, equals('1234'));

    // 3. Change mode: verifies old PIN, then new PIN twice
    completedPin = null;
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: PinLockScreen(
          key: const ValueKey('test_pin_change'),
          mode: PinScreenMode.change,
          expectedPin: '1234',
          onCanUseBiometric: () async => false,
          onCompleted: (pin, bio) async {
            completedPin = pin;
          },
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Joriy PIN kod'), findsOneWidget);

    await enterDigits('1234');
    expect(find.text("PIN kod o'rnating"), findsOneWidget);
    await enterDigits('4321');
    expect(find.text('PIN kodni tasdiqlang'), findsOneWidget);
    await enterDigits('4321');
    expect(completedPin, equals('4321'));
  });

  test('computeSupplierAnomalyWarning flags abnormal spikes and ignores normal amounts',
      () {
    expect(computeSupplierAnomalyWarning(450000, [400000, 420000]), isNull);
    final warn = computeSupplierAnomalyWarning(1200000, [380000, 420000]);
    expect(warn, isNotNull);
    expect(warn, contains('+200%'));
  });

  test('OfflineOutboxStore queues offline writes and flushes FIFO when online',
      () async {
    SharedPreferences.setMockInitialValues({});
    await OfflineOutboxStore.clearAll();

    await OfflineOutboxStore.enqueueCash(
      amount: 500000,
      sourceType: 'main',
      note: 'Oflayn kirim',
    );
    await OfflineOutboxStore.enqueueNakladnoy(
      supplierName: 'Coca Cola',
      amount: 320000,
      paymentMode: 'cash',
    );
    expect(await OfflineOutboxStore.count(), equals(2));

    final hitPaths = <String>[];
    final mockHttp = MockClient((req) async {
      hitPaths.add(req.url.path);
      if (req.url.path == '/cash') {
        return http.Response(
          jsonEncode({
            'id': 1,
            'session_id': 1,
            'amount': 500000,
            'source_type': 'main',
            'note': 'Oflayn kirim',
            'created_at': '2026-11-24 12:00',
            'time_hm': '12:00',
          }),
          200,
        );
      }
      if (req.url.path == '/nakladnoy') {
        return http.Response(jsonEncode({'ok': true}), 200);
      }
      return http.Response('Not found', 404);
    });

    final api = HisobchiApiClient(
      baseUrl: 'https://hisobchi.domen.uz',
      accessToken: 'test-token',
      httpClient: mockHttp,
    );
    final res = await OfflineOutboxStore.flushAll(api);
    expect(res.sent, equals(2));
    expect(res.remaining, equals(0));
    expect(hitPaths, equals(['/cash', '/nakladnoy']));
    expect(await OfflineOutboxStore.count(), equals(0));
  });

  testWidgets('SwipeableNakladnoyTile triggers quickPay and duplicate without dismissing',
      (WidgetTester tester) async {
    var paid = 0;
    var duplicated = 0;
    const item = NakladnoyItem(
      id: 42,
      sessionId: 1,
      displayNum: '#42',
      supplierName: 'Coca Cola',
      amount: 450000,
      paymentMethod: 'cash',
      isDebt: true,
      note: '',
      hasPhoto: false,
      inGroup: true,
      createdAt: '2026-11-20 10:00',
      timeHm: '10:00',
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: Padding(
            padding: const EdgeInsets.all(16),
            child: SwipeableNakladnoyTile(
              item: item,
              onTap: () {},
              onQuickPay: () => paid++,
              onDuplicate: () => duplicated++,
            ),
          ),
        ),
      ),
    );

    // Swipe right -> Quick pay
    await tester.drag(find.byType(SwipeableNakladnoyTile), const Offset(280, 0));
    await tester.pumpAndSettle();
    expect(paid, equals(1));
    expect(find.text('Coca Cola'), findsOneWidget);

    // Swipe left -> Duplicate
    await tester.drag(
        find.byType(SwipeableNakladnoyTile), const Offset(-280, 0));
    await tester.pumpAndSettle();
    expect(duplicated, equals(1));
    expect(find.text('Coca Cola'), findsOneWidget);
  });

  test('Session time spans and multi-smena / 24h date matching format accurately',
      () {
    expect(
      formatSessionTimeSpan(
        reportDate: '2026-11-24',
        status: 'closed',
        openedAt: '2026-11-24 08:30',
        closedAt: '2026-11-24 20:00',
      ),
      equals('08:30–20:00'),
    );
    expect(
      formatSessionTimeSpan(
        reportDate: '2026-11-24',
        status: 'open',
        openedAt: '2026-11-24 20:25',
        closedAt: '',
      ),
      equals('20:25 dan ochiq'),
    );
    expect(
      formatSessionTimeSpan(
        reportDate: '2026-11-23',
        status: 'closed',
        openedAt: '2026-11-23 09:00',
        closedAt: '2026-11-24 14:15',
      ),
      equals('11-23 09:00 → 11-24 14:15'),
    );

    const sutkaSession = HistorySessionItem(
      id: 15,
      reportDate: '2026-11-23',
      status: 'closed',
      openingBalance: 0,
      expectedCash: 500000,
      createdAt: '2026-11-23 09:00',
      closedAt: '2026-11-24 14:15',
      shiftSeq: 2,
      shiftTotal: 2,
    );
    expect(sutkaSession.shiftBadge, equals('2-smena (#15)'));
    expect(sutkaSession.matchesDate('2026-11-23'), isTrue);
    expect(sutkaSession.matchesDate('2026-11-24'), isTrue);
    expect(sutkaSession.matchesDate('2026-11-25'), isFalse);
  });

  test('Camera tilt level: flat is good, slightly tilted warns, steep is bad', () {
    expect(tiltDeviationDegrees(0, 0, 9.8), closeTo(0, 0.01));
    expect(tiltLevelFor(tiltDeviationDegrees(0, 0, 9.8)), TiltLevel.good);
    expect(tiltLevelFor(tiltDeviationDegrees(0, 1.0, 9.76)), TiltLevel.warn);
    expect(tiltLevelFor(tiltDeviationDegrees(0, 2.5, 9.5)), TiltLevel.bad);
    // Upright phone (sheet on a wall) also counts as aligned.
    expect(tiltDeviationDegrees(0, 9.8, 0), closeTo(0, 0.01));
  });

  test('Document frame fractions: landscape frame is wide, portrait is tall', () {
    final p = documentFrameFractions(landscape: false);
    final l = documentFrameFractions(landscape: true);
    const preview = Size(300, 400);
    final pr = p.toRect(preview);
    final lr = l.toRect(preview);
    expect(pr.height, greaterThan(pr.width));
    expect(lr.width, greaterThan(lr.height));
    final mid = FrameFractions.lerp(kPortraitFrame, kLandscapeFrame, 0.5);
    expect(mid.width, closeTo((p.width + l.width) / 2, 1e-9));
  });

  test('processCapturedImage crops to frame, rotates, and flags quality', () {
    final flat = img.Image(width: 400, height: 600);
    img.fill(flat, color: img.ColorRgb8(235, 235, 235));
    final flatJpg = Uint8List.fromList(img.encodeJpg(flat, quality: 90));

    final cropped = processCapturedImage(
      CapturedProcessRequest(
        bytes: flatJpg,
        left: 0.1,
        top: 0.1,
        width: 0.5,
        height: 0.5,
      ),
    );
    expect(cropped.width, 200);
    expect(cropped.height, 300);
    expect(cropped.tooDark, isFalse);
    expect(cropped.blurry, isTrue); // perfectly flat image has no detail

    final rotated = processCapturedImage(
      CapturedProcessRequest(bytes: flatJpg, rotateQuarter: 1),
    );
    expect(rotated.width, 600);
    expect(rotated.height, 400);

    final dark = img.Image(width: 200, height: 200);
    img.fill(dark, color: img.ColorRgb8(10, 10, 10));
    final darkRes = processCapturedImage(
      CapturedProcessRequest(
        bytes: Uint8List.fromList(img.encodeJpg(dark, quality: 90)),
      ),
    );
    expect(darkRes.tooDark, isTrue);
    expect(darkRes.qualityMessage, contains("qorong'i"));

    // Sharp checkerboard is not blurry.
    final sharp = img.Image(width: 240, height: 240);
    for (var y = 0; y < 240; y++) {
      for (var x = 0; x < 240; x++) {
        final on = ((x ~/ 6) + (y ~/ 6)) % 2 == 0;
        sharp.setPixelRgb(x, y, on ? 240 : 20, on ? 240 : 20, on ? 240 : 20);
      }
    }
    final sharpRes = processCapturedImage(
      CapturedProcessRequest(
        bytes: Uint8List.fromList(img.encodeJpg(sharp, quality: 95)),
      ),
    );
    expect(sharpRes.blurry, isFalse);
  });

  test('stitchPagesVertically joins pages into one tall image', () {
    Uint8List page(int w, int h, int shade) {
      final im = img.Image(width: w, height: h);
      img.fill(im, color: img.ColorRgb8(shade, shade, shade));
      return Uint8List.fromList(img.encodeJpg(im, quality: 90));
    }

    final single = page(300, 400, 200);
    expect(stitchPagesVertically([single]), same(single));

    final joined = stitchPagesVertically([page(700, 900, 220), page(700, 900, 180)]);
    final decoded = img.decodeImage(joined)!;
    expect(decoded.width, 1400);
    expect(decoded.height, greaterThan(2 * 1800));
  });

  test('SyncVersionInfo, shouldTriggerRemoteSync, and SyncBus work cleanly', () {
    expect(shouldTriggerRemoteSync(null, 'a:2'), isFalse);
    expect(shouldTriggerRemoteSync('', 'a:2'), isFalse);
    expect(shouldTriggerRemoteSync('a:2', ''), isFalse);
    expect(shouldTriggerRemoteSync('a:2', 'a:2'), isFalse);
    expect(shouldTriggerRemoteSync('a:2', 'a:3'), isTrue);
    expect(shouldTriggerRemoteSync('a:2', 'b:1'), isTrue);

    final info = SyncVersionInfo.fromJson({
      'rev': 'boot1:42',
      'seq': 42,
      'last_event': 'nakladnoy_payments',
      'updated_at': '2026-11-25T10:30:00Z',
      'apk_version': '1.0.30',
      'apk_build': 30,
      'web_version': '123456-789',
    });
    expect(info.rev, 'boot1:42');
    expect(info.seq, 42);
    expect(info.lastEvent, 'nakladnoy_payments');
    expect(info.apkVersion, '1.0.30');
    expect(info.apkBuild, 30);
    expect(info.webVersion, '123456-789');

    var ticks = 0;
    void listener() => ticks++;
    SyncBus.remoteChangeTick.addListener(listener);
    try {
      SyncBus.notifyRemoteChange();
      SyncBus.notifyRemoteChange();
      expect(ticks, equals(2));
    } finally {
      SyncBus.remoteChangeTick.removeListener(listener);
    }
  });

  testWidgets(
      '3D cube math projects 6 depth-sorted faces and Interactive3DFintechCube handles drag & tap',
      (WidgetTester tester) async {
    final faces = computeCubeFaces(0.5, 0.7, 0.1, const Size(200, 200));
    expect(faces.length, equals(6));
    for (var i = 1; i < faces.length; i++) {
      expect(faces[i].avgZ, greaterThanOrEqualTo(faces[i - 1].avgZ));
    }
    for (final f in faces) {
      expect(f.points.length, equals(4));
      expect(f.light, inInclusiveRange(0.0, 1.0));
    }

    var started = 0;
    var ended = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: Center(
            child: Interactive3DFintechCube(
              size: 160,
              continuousSpin: false,
              onInteractStart: () => started++,
              onInteractEnd: () => ended++,
            ),
          ),
        ),
      ),
    );
    await tester.pump(const Duration(milliseconds: 50));
    await tester.drag(find.byType(Interactive3DFintechCube), const Offset(55, -25));
    await tester.pump(const Duration(milliseconds: 50));
    await tester.tap(find.byType(Interactive3DFintechCube));
    await tester.pump(const Duration(milliseconds: 50));
    // Settle intro & inertia cleanly
    await tester.pumpAndSettle(const Duration(milliseconds: 200));

    expect(started, greaterThanOrEqualTo(2));
    expect(ended, greaterThanOrEqualTo(2));
  });

  test('hasNakladnoyEdits and buildNakladnoyEditSummary detect changes accurately',
      () {
    expect(
      hasNakladnoyEdits(
        originalSupplier: 'Coca Cola',
        originalAmount: 450000,
        originalNote: 'naqd',
        currentSupplier: 'Coca Cola',
        currentAmountText: '450 000',
        currentNote: 'naqd',
      ),
      isFalse,
    );
    expect(
      hasNakladnoyEdits(
        originalSupplier: 'Coca Cola',
        originalAmount: 450000,
        originalNote: '',
        currentSupplier: 'Pepsi',
        currentAmountText: '450 000',
        currentNote: '',
      ),
      isTrue,
    );
    expect(
      hasNakladnoyEdits(
        originalSupplier: 'Coca Cola',
        originalAmount: 450000,
        originalNote: '',
        currentSupplier: 'Coca Cola',
        currentAmountText: '500 000',
        currentNote: '',
      ),
      isTrue,
    );

    final summary = buildNakladnoyEditSummary(
      oldSupplier: 'Coca Cola',
      oldAmount: 450000,
      oldNote: '',
      newSupplier: 'Pepsi',
      newAmount: 500000,
      newNote: 'chek bor',
    );
    expect(summary, contains('Coca Cola → Pepsi'));
    expect(summary, contains('450 000'));
    expect(summary, contains('500 000'));
    expect(summary, contains('Izoh: chek bor'));
  });

  testWidgets(
      'showTopSlideNotification slides in at top overlay and renders title & subtitle',
      (WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: Builder(
            builder: (ctx) => Center(
              child: ElevatedButton(
                onPressed: () {
                  showTopSlideNotification(
                    ctx,
                    title: "Nakladnoy o'zgartirildi",
                    subtitle: "Coca Cola • 450 000 → 500 000 so'm",
                    tone: TopNotifyTone.edit,
                    duration: const Duration(milliseconds: 900),
                  );
                },
                child: const Text('Trigger'),
              ),
            ),
          ),
        ),
      ),
    );

    await tester.tap(find.text('Trigger'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 350));

    expect(find.text("Nakladnoy o'zgartirildi"), findsOneWidget);
    expect(find.text("Coca Cola • 450 000 → 500 000 so'm"), findsOneWidget);

    // Wait for auto-dismiss timer + reverse animation to finish cleanly
    await tester.pump(const Duration(milliseconds: 1000));
    await tester.pumpAndSettle();
    expect(find.text("Nakladnoy o'zgartirildi"), findsNothing);
  });

  testWidgets(
      'Hisobchi3DWelcomeScreen plays 3.2s cosmic 3D squircle splash then enters',
      (WidgetTester tester) async {
    var continued = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Hisobchi3DWelcomeScreen(
          onContinue: () => continued++,
        ),
      ),
    );

    await tester.pump(const Duration(milliseconds: 500));
    expect(find.byType(HisobchiSplash), findsOneWidget);
    expect(continued, equals(0));

    // Still animating at 2.5s
    await tester.pump(const Duration(milliseconds: 2000));
    expect(continued, equals(0));

    // Completes cleanly at ~3.2s
    await tester.pump(const Duration(milliseconds: 900));
    expect(continued, equals(1));
  });

  testWidgets(
      'HeroBalanceCard renders Pul oldim and Xarajat buttons without Egadan',
      (WidgetTester tester) async {
    final summary = StatusSummary.fromJson({
      'session_id': 1,
      'report_date': '2026-11-25',
      'session_status': 'open',
      'opened_at': '2026-11-25 09:00',
      'closed_at': '',
      'opening_balance': 200000,
      'main_cash_in': 1000000,
      'kassa_debt_today': 0,
      'kassa_repay_today': 0,
      'expense_today': 75000,
      'total_available_inflow': 1200000,
      'total_nakladnoy_spent': 300000,
      'total_card_spent': 0,
      'total_transfer_spent': 0,
      'total_debt_nakladnoy': 0,
      'expected_cash': 825000,
      'total_kassa_debt_outstanding': 0,
      'all_unpaid_debt_count': 0,
      'all_unpaid_debt_total': 0,
      'group_info': {'bound': true, 'chat_id': -1001, 'title': 'Guruh'},
      'cash_transactions': [],
      'nakladnoys': [],
    });
    expect(summary.expenseToday, equals(75000));

    var pulOldimTapped = 0;
    var kassaTapped = 0;
    var xarajatTapped = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: SingleChildScrollView(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: HeroBalanceCard(
                summary: summary,
                onAddCash: () => pulOldimTapped++,
                onKassaDebt: () => kassaTapped++,
                onExpense: () => xarajatTapped++,
              ),
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Egadan'), findsNothing);
    expect(find.text('Egadan oldim'), findsNothing);
    expect(find.text('Qaytarish'), findsNothing);
    expect(find.text('Pul oldim'), findsNWidgets(2)); // Sub-stat + action button
    expect(find.text('Kassa'), findsOneWidget);
    expect(find.text('Xarajat'), findsNWidgets(2)); // Sub-stat + action button

    await tester.tap(find.widgetWithText(InkWell, 'Xarajat'));
    await tester.pump();
    expect(xarajatTapped, equals(1));

    await tester.tap(find.widgetWithText(InkWell, 'Kassa'));
    await tester.pump();
    expect(kassaTapped, equals(1));

    await tester.tap(find.widgetWithText(InkWell, 'Pul oldim'));
    await tester.pump();
    expect(pulOldimTapped, equals(1));
  });

  testWidgets(
      'Flagship HisobchiSplash renders 3D depth, shimmer title, and drag/tap',
      (WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: const HisobchiSplash(
          title: 'Hisobchi',
          subtitle: 'Tayyorlanmoqda...',
        ),
      ),
    );
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('Hisobchi'), findsOneWidget);
    expect(find.text('Tayyorlanmoqda...'), findsOneWidget);

    // Interactive drag & tap on 3D splash emblem should not throw
    await tester.drag(find.byType(HisobchiSplash), const Offset(30, -20));
    await tester.pump(const Duration(milliseconds: 50));
    await tester.tap(find.byType(HisobchiSplash));
    await tester.pump(const Duration(milliseconds: 50));
  });

  testWidgets(
      'FloatingGlassBottomNav renders 4 tabs, badges, and switches index on tap',
      (WidgetTester tester) async {
    var selected = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: StatefulBuilder(
          builder: (context, setState) => Scaffold(
            extendBody: true,
            body: const SizedBox.expand(),
            bottomNavigationBar: FloatingGlassBottomNav(
              selectedIndex: selected,
              onDestinationSelected: (i) => setState(() => selected = i),
              destinations: const [
                FloatingNavDestination(
                  icon: Icons.space_dashboard_outlined,
                  selectedIcon: Icons.space_dashboard_rounded,
                  label: 'Dashboard',
                ),
                FloatingNavDestination(
                  icon: Icons.receipt_long_outlined,
                  selectedIcon: Icons.receipt_long_rounded,
                  label: 'Amallar',
                  badgeCount: 5,
                ),
                FloatingNavDestination(
                  icon: Icons.storefront_outlined,
                  selectedIcon: Icons.storefront_rounded,
                  label: "Ta'minotchilar",
                  badgeCount: 12,
                ),
                FloatingNavDestination(
                  icon: Icons.assessment_outlined,
                  selectedIcon: Icons.assessment_rounded,
                  label: 'Smena',
                ),
              ],
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Dashboard'), findsOneWidget);
    expect(find.text('Amallar'), findsOneWidget);
    expect(find.text("Ta'minotchilar"), findsOneWidget);
    expect(find.text('Smena'), findsOneWidget);
    expect(find.text('5'), findsOneWidget);
    expect(find.text('12'), findsOneWidget);

    await tester.tap(find.text("Ta'minotchilar"));
    await tester.pumpAndSettle();
    expect(selected, equals(2));

    await tester.tap(find.text('Smena'));
    await tester.pumpAndSettle();
    expect(selected, equals(3));
  });

  testWidgets(
      'DashboardAnalyticsSection renders glowing distribution, neon KPI cards, and bar/line chart toggle',
      (WidgetTester tester) async {
    final summary = StatusSummary.fromJson({
      'session_id': 10,
      'report_date': '2026-11-26',
      'session_status': 'open',
      'opened_at': '2026-11-26 08:30',
      'closed_at': '',
      'opening_balance': 500000,
      'main_cash_in': 2000000,
      'kassa_debt_today': 0,
      'kassa_repay_today': 0,
      'expense_today': 50000,
      'total_available_inflow': 2500000,
      'total_nakladnoy_spent': 950000,
      'total_card_spent': 300000,
      'total_transfer_spent': 200000,
      'total_debt_nakladnoy': 150000,
      'expected_cash': 1500000,
      'total_kassa_debt_outstanding': 0,
      'all_unpaid_debt_count': 1,
      'all_unpaid_debt_total': 150000,
      'group_info': {'bound': true, 'chat_id': -1001, 'title': 'Guruh'},
      'cash_transactions': [],
      'nakladnoys': [
        {
          'id': 1,
          'session_id': 10,
          'display_num': '#1',
          'supplier_name': 'Coca Cola',
          'amount': 950000,
          'payment_method': 'cash',
          'is_debt': false,
          'note': '',
          'has_photo': false,
          'in_group': true,
          'created_at': '2026-11-26 10:00',
          'time_hm': '10:00',
        },
        {
          'id': 2,
          'session_id': 10,
          'display_num': '#2',
          'supplier_name': 'Pepsi',
          'amount': 300000,
          'payment_method': 'card',
          'is_debt': false,
          'note': '',
          'has_photo': false,
          'in_group': true,
          'created_at': '2026-11-26 11:00',
          'time_hm': '11:00',
        },
      ],
    });

    final series = [
      {'date': '2026-11-24', 'label': '24-noy', 'spent': 400000, 'cash_in': 600000, 'count': 2},
      {'date': '2026-11-25', 'label': '25-noy', 'spent': 750000, 'cash_in': 1000000, 'count': 3},
      {'date': '2026-11-26', 'label': '26-noy', 'spent': 950000, 'cash_in': 2000000, 'count': 2},
    ];

    String? tappedFilter;
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: SingleChildScrollView(
            padding: const EdgeInsets.all(16),
            child: DashboardAnalyticsSection(
              summary: summary,
              canWrite: true,
              dailySeries: series,
              onSelectPeriodKey: (_) {},
              onPickCustomDateRange: () {},
              onTapPaymentFilter: (mode) => tappedFilter = mode,
              onOpenNakladnoyTab: () {},
              onTapNakladnoy: (_) {},
              onEditCashTx: (_) {},
              onDeleteCashTx: (_) {},
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Xarajatlar taqsimoti'), findsOneWidget);
    expect(find.text('Ustun'), findsOneWidget);
    expect(find.text('Chiziq'), findsOneWidget);
    expect(find.text("NAQD TO'LOV"), findsOneWidget);

    // Toggle to smooth line chart mode and back without issues
    await tester.tap(find.text('Chiziq'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Ustun'));
    await tester.pumpAndSettle();

    // Tapping KPI card triggers payment filter callback
    await tester.ensureVisible(find.text("NAQD TO'LOV"));
    await tester.pumpAndSettle();
    await tester.tap(find.text("NAQD TO'LOV"));
    await tester.pump();
    expect(tappedFilter, equals('cash'));
  });

  test('CashReconciliationItem parses interim and closing sverka records accurately',
      () {
    final interim = CashReconciliationItem.fromJson({
      'id': 7,
      'session_id': 12,
      'report_date': '2026-11-26',
      'kind': 'interim',
      'expected_cash': 1500000,
      'counted_cash': 1480000,
      'difference': -20000,
      'note': 'Tushlik sverkasi',
      'created_at': '2026-11-26 14:10',
      'time_hm': '14:10',
    });
    expect(interim.id, equals(7));
    expect(interim.isClosing, isFalse);
    expect(interim.expectedCash, equals(1500000));
    expect(interim.countedCash, equals(1480000));
    expect(interim.difference, equals(-20000));
    expect(interim.timeHm, equals('14:10'));
    expect(interim.note, equals('Tushlik sverkasi'));

    final closing = CashReconciliationItem.fromJson({
      'id': 8,
      'session_id': 12,
      'report_date': '2026-11-26',
      'kind': 'closing',
      'expected_cash': 1500000,
      'counted_cash': 1505000,
      'difference': 5000,
      'note': 'Kechki yopish',
      'created_at': '2026-11-26 21:00',
      'time_hm': '21:00',
    });
    expect(closing.isClosing, isTrue);
    expect(closing.difference, equals(5000));
    expect(closing.timeHm, equals('21:00'));
  });

  testWidgets(
      'Hisobchi3DEmblem renders 3D glossy emblem and settles cleanly after drag & tap',
      (WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: const Scaffold(
          body: Stack(
            children: [
              Positioned.fill(child: HisobchiBottomHorizonArc()),
              Center(child: Hisobchi3DEmblem(size: 120)),
            ],
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.byType(Hisobchi3DEmblem), findsOneWidget);
    expect(find.byType(HisobchiBottomHorizonArc), findsOneWidget);

    await tester.drag(find.byType(Hisobchi3DEmblem), const Offset(32, -20));
    await tester.pumpAndSettle();
    await tester.tap(find.byType(Hisobchi3DEmblem));
    await tester.pumpAndSettle();
  });

  testWidgets(
      'HisobchiSplash advances dynamic boot stages cleanly without leaking timers',
      (WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: const HisobchiSplash(),
      ),
    );

    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('Ilova tayyorlanmoqda...'), findsOneWidget);

    await tester.pump(const Duration(milliseconds: 950));
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('Kassa va sinxronizatsiya ulanmoqda...'), findsOneWidget);

    await tester.pump(const Duration(milliseconds: 1000));
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('Hisobchi tayyor!'), findsOneWidget);
  });

  testWidgets(
      'mainTabScrollBottomPadding clears floating bottom nav, 3-button bar, and FAB',
      (WidgetTester tester) async {
    late double padWithFab;
    late double padNoFab;

    await tester.pumpWidget(
      MediaQuery(
        data: const MediaQueryData(
          size: Size(390, 844),
          padding: EdgeInsets.only(bottom: 48),
          viewPadding: EdgeInsets.only(bottom: 48),
        ),
        child: Directionality(
          textDirection: TextDirection.ltr,
          child: Builder(
            builder: (context) {
              padWithFab = mainTabScrollBottomPadding(context, hasFab: true);
              padNoFab = mainTabScrollBottomPadding(context, hasFab: false);
              return const SizedBox.shrink();
            },
          ),
        ),
      ),
    );

    expect(padWithFab, greaterThan(padNoFab));
    expect(padNoFab, greaterThanOrEqualTo(160.0));
    expect(padWithFab, greaterThanOrEqualTo(228.0));
  });

  test('AppPinHasher computes FIPS SHA-256, salted hashes, and enforces HTTPS normalization', () {
    // Known FIPS 180-4 SHA-256("abc") vector
    final digest = AppPinHasher.sha256Bytes(utf8.encode('abc'));
    final hex = digest.map((b) => b.toRadixString(16).padLeft(2, '0')).join();
    expect(hex, equals('ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'));

    final hashed1 = AppPinHasher.hashPin('2580');
    final hashed2 = AppPinHasher.hashPin('2580');
    expect(AppPinHasher.isHashed(hashed1), isTrue);
    expect(hashed1, isNot(equals(hashed2))); // random salt
    expect(AppPinHasher.verifyPin('2580', hashed1), isTrue);
    expect(AppPinHasher.verifyPin('9999', hashed1), isFalse);
    expect(AppPinHasher.verifyPin('2580', '2580'), isTrue); // legacy compatibility

    expect(
      HisobchiApiClient.normalizeBaseUrl('http://hisobchi.okaposai.uz/'),
      equals('https://hisobchi.okaposai.uz'),
    );
    expect(
      HisobchiApiClient.normalizeBaseUrl('http://127.0.0.1:8088'),
      equals('http://127.0.0.1:8088'),
    );
  });

  testWidgets('PinLockScreen locks keypad for 30s after 5 wrong PIN attempts',
      (WidgetTester tester) async {
    SharedPreferences.setMockInitialValues({});
    final hashed = AppPinHasher.hashPin('1357');
    var unlocked = false;

    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: PinLockScreen(
          mode: PinScreenMode.unlock,
          expectedPin: hashed,
          onCompleted: (_, __) async => unlocked = true,
        ),
      ),
    );
    await tester.pumpAndSettle();

    Future<void> enterPin(String digits) async {
      for (final ch in digits.split('')) {
        await tester.tap(find.text(ch).first);
        await tester.pump(const Duration(milliseconds: 20));
      }
      await tester.pump(const Duration(milliseconds: 120));
    }

    for (var i = 0; i < 5; i++) {
      await enterPin('0000');
    }
    expect(unlocked, isFalse);
    expect(find.textContaining('xato urinish'), findsOneWidget);

    // Keypad is now locked out: entering correct PIN should NOT unlock during cooldown
    await enterPin('1357');
    expect(unlocked, isFalse);
  });

  test('OfflineOutboxStore deduplicates enqueue and forwards X-Idempotency-Key headers',
      () async {
    SharedPreferences.setMockInitialValues({});
    await OfflineOutboxStore.clearAll();

    final cashKey = generateIdempotencyKey('cash');
    final nakKey = generateIdempotencyKey('nak');
    final debtKey = generateIdempotencyKey('debt');
    expect(cashKey, isNot(equals(generateIdempotencyKey('cash'))));

    // Repeated enqueue with identical idempotency key must stay deduplicated
    expect(
      await OfflineOutboxStore.enqueueCash(
        amount: 250000,
        sourceType: 'main',
        idempotencyKey: cashKey,
      ),
      equals(1),
    );
    expect(
      await OfflineOutboxStore.enqueueCash(
        amount: 250000,
        sourceType: 'main',
        idempotencyKey: cashKey,
      ),
      equals(1),
    );
    expect(
      await OfflineOutboxStore.enqueueNakladnoy(
        supplierName: 'OMBOR',
        amount: 150000,
        paymentMode: 'cash',
        idempotencyKey: nakKey,
      ),
      equals(2),
    );
    expect(
      await OfflineOutboxStore.enqueuePayDebt(
        paymentId: 12,
        paymentMethod: 'cash',
        idempotencyKey: debtKey,
      ),
      equals(3),
    );

    final seenKeys = <String, String?>{};
    final mockHttp = MockClient((req) async {
      seenKeys[req.url.path] = req.headers['X-Idempotency-Key'];
      if (req.url.path == '/cash') {
        return http.Response(
          jsonEncode({
            'id': 1,
            'session_id': 1,
            'amount': 250000,
            'source_type': 'main',
            'note': '',
            'created_at': '2026-11-26 12:00',
            'time_hm': '12:00',
          }),
          200,
        );
      }
      if (req.url.path == '/nakladnoy') {
        return http.Response(jsonEncode({'ok': true}), 200);
      }
      return http.Response(
        jsonEncode({
          'id': 12,
          'session_id': 1,
          'display_num': '#12',
          'supplier_name': 'OMBOR',
          'amount': 100000,
          'payment_method': 'cash',
          'is_debt': false,
          'note': '',
          'has_photo': false,
          'in_group': false,
          'created_at': '2026-11-26 12:00',
          'time_hm': '12:00',
        }),
        200,
      );
    });

    final api = HisobchiApiClient(
      baseUrl: 'https://hisobchi.okaposai.uz',
      accessToken: 'tok',
      httpClient: mockHttp,
    );
    final res = await OfflineOutboxStore.flushAll(api);
    expect(res.sent, equals(3));
    expect(res.remaining, equals(0));
    expect(seenKeys['/cash'], equals(cashKey));
    expect(seenKeys['/nakladnoy'], equals(nakKey));
    expect(seenKeys['/nakladnoy/12/paid'], equals(debtKey));
  });

  test(
      'StatusSummary parses main_return_today and uncertain outbox skips duplicate server entries',
      () async {
    SharedPreferences.setMockInitialValues({});
    await OfflineOutboxStore.clearAll();

    expect(
      isUncertainNetworkError(TimeoutException('timed out after 25s')),
      isTrue,
    );
    expect(
      isUncertainNetworkError(Exception('Connection reset by peer')),
      isTrue,
    );
    expect(
      isUncertainNetworkError(
          Exception('SocketException: Failed host lookup: hisobchi')),
      isFalse,
    );
    expect(
      isUncertainNetworkError(const ApiException('Bad request', statusCode: 400)),
      isFalse,
    );

    final parsedWithReturn = StatusSummary.fromJson({
      'session_id': 7,
      'report_date': '2026-11-26',
      'session_status': 'open',
      'opening_balance': 0,
      'main_cash_in': 30000000,
      'main_return_today': 10000000,
      'kassa_debt_today': 0,
      'kassa_repay_today': 0,
      'expense_today': 0,
      'total_available_inflow': 20000000,
      'total_nakladnoy_spent': 0,
      'total_card_spent': 0,
      'total_transfer_spent': 0,
      'total_debt_nakladnoy': 0,
      'expected_cash': 20000000,
      'total_kassa_debt_outstanding': 0,
      'all_unpaid_debt_count': 0,
      'all_unpaid_debt_total': 0,
      'group_info': {'bound': false},
      'cash_transactions': [],
      'nakladnoys': [],
    });
    expect(parsedWithReturn.mainReturnToday, equals(10000000.0));

    // Rapid content dedup within 30s even with different keys
    await OfflineOutboxStore.enqueueCash(
      amount: 30000000,
      sourceType: 'main',
      note: 'Seyf',
      idempotencyKey: 'k1',
      uncertain: true,
    );
    final countAfterRapid = await OfflineOutboxStore.enqueueCash(
      amount: 30000000,
      sourceType: 'main',
      note: 'Seyf',
      idempotencyKey: 'k2',
      uncertain: true,
    );
    expect(countAfterRapid, equals(1));

    // Now simulate server already holding that 30 000 000 tx -> flush must check /status and skip POST /cash
    final now = DateTime.now();
    String two(int n) => n.toString().padLeft(2, '0');
    final serverCreated =
        '${now.year}-${two(now.month)}-${two(now.day)} ${two(now.hour)}:${two(now.minute)}';
    var cashPostCalls = 0;
    final statusMock = MockClient((req) async {
      if (req.url.path == '/status') {
        return http.Response(
          jsonEncode({
            'session_id': 7,
            'report_date': '2026-11-26',
            'session_status': 'open',
            'opening_balance': 0,
            'main_cash_in': 30000000,
            'main_return_today': 0,
            'kassa_debt_today': 0,
            'kassa_repay_today': 0,
            'expense_today': 0,
            'total_available_inflow': 30000000,
            'total_nakladnoy_spent': 0,
            'total_card_spent': 0,
            'total_transfer_spent': 0,
            'total_debt_nakladnoy': 0,
            'expected_cash': 30000000,
            'total_kassa_debt_outstanding': 0,
            'all_unpaid_debt_count': 0,
            'all_unpaid_debt_total': 0,
            'group_info': {'bound': false},
            'cash_transactions': [
              {
                'id': 99,
                'session_id': 7,
                'amount': 30000000,
                'source_type': 'main',
                'note': 'Seyf',
                'created_at': serverCreated,
                'time_hm': '${two(now.hour)}:${two(now.minute)}',
              },
            ],
            'nakladnoys': [],
          }),
          200,
        );
      }
      if (req.url.path == '/cash') {
        cashPostCalls++;
        return http.Response(
          jsonEncode({
            'id': 100,
            'session_id': 7,
            'amount': 30000000,
            'source_type': 'main',
            'note': 'Seyf',
            'created_at': serverCreated,
            'time_hm': '${two(now.hour)}:${two(now.minute)}',
          }),
          200,
        );
      }
      return http.Response('{}', 404);
    });

    final apiPresent = HisobchiApiClient(
      baseUrl: 'https://hisobchi.okaposai.uz',
      accessToken: 'tok',
      httpClient: statusMock,
    );
    final resPresent = await OfflineOutboxStore.flushAll(apiPresent);
    expect(resPresent.remaining, equals(0));
    expect(resPresent.sent, equals(1));
    expect(cashPostCalls, equals(0));

    // If server does NOT have a matching entry, uncertain item IS sent once
    await OfflineOutboxStore.enqueueCash(
      amount: 10000000,
      sourceType: 'main_return',
      note: 'Qaytdi',
      idempotencyKey: 'k_ret',
      uncertain: true,
    );
    final resMissing = await OfflineOutboxStore.flushAll(apiPresent);
    expect(resMissing.remaining, equals(0));
    expect(resMissing.sent, equals(1));
    expect(cashPostCalls, equals(1));
  });

  testWidgets(
      'showTopSlideNotification fast-dismisses on tap and invokes actionLabel callback',
      (WidgetTester tester) async {
    var undoCalls = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: Builder(
            builder: (ctx) => Center(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  ElevatedButton(
                    onPressed: () {
                      showTopSlideNotification(
                        ctx,
                        title: 'Tap dismiss test',
                        duration: const Duration(seconds: 5),
                      );
                    },
                    child: const Text('ShowTap'),
                  ),
                  ElevatedButton(
                    onPressed: () {
                      showTopSlideNotification(
                        ctx,
                        title: "Nakladnoy o'chirildi",
                        tone: TopNotifyTone.edit,
                        duration: const Duration(seconds: 5),
                        actionLabel: 'Bekor qilish',
                        onAction: () => undoCalls++,
                      );
                    },
                    child: const Text('ShowUndo'),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );

    // 1. Tap on notification -> fast-dismisses well before the 5s timer
    await tester.tap(find.text('ShowTap'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 520));
    expect(find.text('Tap dismiss test'), findsOneWidget);

    await tester.tap(find.text('Tap dismiss test'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 220));
    expect(find.text('Tap dismiss test'), findsNothing);

    // 2. Action button ('Bekor qilish') fires callback and fast-dismisses
    await tester.tap(find.text('ShowUndo'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 520));
    expect(find.text('Bekor qilish'), findsOneWidget);

    await tester.tap(find.text('Bekor qilish'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 220));
    expect(undoCalls, equals(1));
    expect(find.text("Nakladnoy o'chirildi"), findsNothing);
  });

  testWidgets(
      'MergeSuppliersSheet shows Nafis/nafis/нафис duplicate group and submits merge',
      (WidgetTester tester) async {
    Map<String, dynamic>? sentPayload;
    final mockHttp = MockClient((req) async {
      if (req.url.path == '/suppliers/merge') {
        sentPayload = Map<String, dynamic>.from(jsonDecode(req.body) as Map);
        return http.Response(
          jsonEncode({
            'ok': true,
            'target_name': 'Nafis',
            'aliases': ['нафис'],
            'updated_nakladnoys': 2,
            'updated_debts': 1,
          }),
          200,
        );
      }
      if (req.url.path == '/suppliers/directory') {
        return http.Response(
          jsonEncode({
            'suppliers_count': 1,
            'grand_total': 900000,
            'total_unpaid_debt': 0,
            'total_nasiya_balance': 0,
            'duplicate_groups': [],
            'suppliers': [
              {
                'supplier_name': 'Nafis',
                'aliases': ['нафис'],
                'total_count': 3,
                'total_amount': 900000,
              }
            ],
          }),
          200,
        );
      }
      return http.Response('{}', 200);
    });

    final api = HisobchiApiClient(
      baseUrl: 'https://hisobchi.okaposai.uz',
      accessToken: 'tok',
      httpClient: mockHttp,
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: MergeSuppliersSheet(
            api: api,
            initialSuppliers: const [
              {'supplier_name': 'Nafis', 'aliases': [], 'total_count': 2},
              {'supplier_name': 'nafis', 'aliases': [], 'total_count': 1},
              {'supplier_name': 'нафис', 'aliases': [], 'total_count': 1},
            ],
            initialDuplicateGroups: const [
              {
                'suggested_target': 'Nafis',
                'total_count': 4,
                'variants': [
                  {'name': 'Nafis', 'count': 2},
                  {'name': 'nafis', 'count': 1},
                  {'name': 'нафис', 'count': 1},
                ],
              }
            ],
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Birlashtirish → Nafis'), findsOneWidget);
    await tester.tap(find.text('Birlashtirish → Nafis'));
    await tester.pumpAndSettle();

    expect(sentPayload, isNotNull);
    expect(sentPayload!['target_name'], equals('Nafis'));
    expect(
      (sentPayload!['source_names'] as List),
      containsAll(['Nafis', 'nafis', 'нафис']),
    );
    // Let top-slide notification timer finish cleanly
    await tester.pump(const Duration(seconds: 4));
    await tester.pumpAndSettle();
  });

  test('CashReconciliationSummary and item snapshot fields parse accurately', () {
    final sum = CashReconciliationSummary.fromJson({
      'closing_count': 3,
      'closing_total_plus': 60000,
      'closing_total_minus': -100000,
      'closing_net_diff': -40000,
      'closing_exact_count': 1,
      'interim_count': 2,
      'interim_total_plus': 15000,
      'interim_total_minus': -5000,
      'interim_net_diff': 10000,
    });
    expect(sum.closingCount, equals(3));
    expect(sum.closingTotalPlus, equals(60000));
    expect(sum.closingTotalMinus, equals(-100000));
    expect(sum.closingNetDiff, equals(-40000));
    expect(sum.interimNetDiff, equals(10000));

    final item = CashReconciliationItem.fromJson({
      'id': 15,
      'session_id': 9,
      'report_date': '2026-11-27',
      'kind': 'closing',
      'opening_balance': 1900000,
      'cash_in_total': 4000000,
      'cash_out_total': 2500000,
      'expected_cash': 3400000,
      'counted_cash': 3460000,
      'difference': 60000,
      'note': 'Kun yopildi',
      'created_at': '2026-11-27 21:00',
      'time_hm': '21:00',
    });
    expect(item.openingBalance, equals(1900000));
    expect(item.cashInTotal, equals(4000000));
    expect(item.cashOutTotal, equals(2500000));
    expect(item.expectedCash, equals(3400000));
    expect(item.countedCash, equals(3460000));
    expect(item.difference, equals(60000));
  });

  testWidgets(
      'SplitSupplierSheet picks alias chip, selects check/debt, and submits POST /suppliers/split',
      (WidgetTester tester) async {
    Map<String, dynamic>? splitPayload;
    final mockHttp = MockClient((req) async {
      if (req.url.path == '/suppliers/profile') {
        return http.Response.bytes(
          utf8.encode(jsonEncode({
            'supplier_name': 'Nafis',
            'aliases': ['Alisher', 'нафис'],
            'total_count': 2,
            'total_amount': 820000,
            'items': [
              {
                'id': 101,
                'session_id': 1,
                'display_num': '#1',
                'supplier_name': 'Nafis',
                'amount': 500000,
                'payment_method': 'cash',
                'is_debt': false,
                'note': 'Nafis chek',
                'has_photo': false,
                'in_group': false,
                'created_at': '2026-11-27 10:00',
                'time_hm': '10:00',
                'report_date': '2026-11-27',
              },
              {
                'id': 102,
                'session_id': 1,
                'display_num': '#2',
                'supplier_name': 'Nafis',
                'amount': 320000,
                'payment_method': 'cash',
                'is_debt': false,
                'note': 'Alisher chek',
                'has_photo': false,
                'in_group': false,
                'created_at': '2026-11-27 11:00',
                'time_hm': '11:00',
                'report_date': '2026-11-27',
              },
            ],
            'nasiya_entries': [
              {
                'id': 55,
                'supplier_name': 'Nafis',
                'entry_type': 'debt',
                'amount': 150000,
                'note': 'Alisher qarzi',
                'created_at': '2026-11-27 11:05',
              },
            ],
          })),
          200,
          headers: {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.url.path == '/suppliers/split' && req.method == 'POST') {
        splitPayload = jsonDecode(req.body) as Map<String, dynamic>;
        return http.Response.bytes(
          utf8.encode(jsonEncode({
            'ok': true,
            'from_supplier': 'Nafis',
            'new_supplier_name': 'Alisher',
            'moved_nakladnoys': 1,
            'moved_debts': 1,
            'remaining_aliases': ['нафис'],
          })),
          200,
          headers: {'content-type': 'application/json; charset=utf-8'},
        );
      }
      return http.Response('{}', 200);
    });

    final api = HisobchiApiClient(
      baseUrl: 'https://hisobchi.okaposai.uz',
      accessToken: 'tok',
      httpClient: mockHttp,
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: SplitSupplierSheet(
            api: api,
            fromSupplier: 'Nafis',
            initialAliases: const ['Alisher', 'нафис'],
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // Tap alias chip "Alisher"
    expect(find.text('Alisher'), findsOneWidget);
    await tester.tap(find.text('Alisher'));
    await tester.pumpAndSettle();

    // Select Alisher's check (#102) and nasiya entry (#55)
    final checkFinder = find.textContaining('Alisher chek');
    await tester.ensureVisible(checkFinder);
    await tester.pumpAndSettle();
    await tester.tap(checkFinder);
    await tester.pumpAndSettle();

    final debtFinder = find.textContaining('Alisher qarzi');
    await tester.scrollUntilVisible(
      debtFinder,
      150,
      scrollable: find.byType(Scrollable).first,
    );
    await tester.ensureVisible(debtFinder);
    await tester.pumpAndSettle();
    await tester.tap(debtFinder);
    await tester.pumpAndSettle();

    // Submit split
    await tester.tap(find.textContaining('Ajratib chiqarish (2 ta'));
    await tester.pumpAndSettle();

    expect(splitPayload, isNotNull);
    expect(splitPayload!['from_supplier'], equals('Nafis'));
    expect(splitPayload!['new_supplier_name'], equals('Alisher'));
    expect(splitPayload!['payment_ids'], equals([102]));
    expect(splitPayload!['debt_ids'], equals([55]));
    expect(splitPayload!['remove_aliases'], equals(['Alisher']));

    await tester.pump(const Duration(seconds: 4));
    await tester.pumpAndSettle();
  });

  testWidgets(
      'MergeSuppliersSheet shows recent merge history and calls POST /suppliers/merge/{id}/undo',
      (WidgetTester tester) async {
    int? undoneMergeId;
    var historyItems = <Map<String, dynamic>>[
      {
        'id': 77,
        'target_name': 'Nafis',
        'merged_sources': ['Nafis', 'Alisher'],
        'updated_nakladnoys': 2,
        'updated_debts': 1,
        'is_reverted': false,
        'created_at': '2026-11-27 11:30',
      },
    ];
    final mockHttp = MockClient((req) async {
      if (req.url.path == '/suppliers/merge-history') {
        return http.Response(
          jsonEncode({'count': historyItems.length, 'items': historyItems}),
          200,
        );
      }
      if (req.url.path == '/suppliers/merge/77/undo' && req.method == 'POST') {
        undoneMergeId = 77;
        historyItems = [];
        return http.Response(
          jsonEncode({
            'ok': true,
            'merge_id': 77,
            'target_name': 'Nafis',
            'restored_nakladnoys': 2,
            'restored_debts': 1,
          }),
          200,
        );
      }
      if (req.url.path == '/suppliers/directory') {
        return http.Response(
          jsonEncode({'duplicate_groups': [], 'suppliers': []}),
          200,
        );
      }
      return http.Response('{}', 200);
    });

    final api = HisobchiApiClient(
      baseUrl: 'https://hisobchi.okaposai.uz',
      accessToken: 'tok',
      httpClient: mockHttp,
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: MergeSuppliersSheet(
            api: api,
            initialSuppliers: const [],
            initialDuplicateGroups: const [],
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    await tester.scrollUntilVisible(
      find.text('Bekor qilish'),
      200,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.textContaining('Nafis, Alisher → Nafis'), findsOneWidget);
    await tester.tap(find.text('Bekor qilish'));
    await tester.pumpAndSettle();

    expect(undoneMergeId, equals(77));
    await tester.pump(const Duration(seconds: 4));
    await tester.pumpAndSettle();
  });

  testWidgets(
      'Figma 3D icons and Obsidian-Emerald atmosphere tokens render cleanly',
      (WidgetTester tester) async {
    expect(AppTokens.brand, equals(const Color(0xFF0CCE42)));
    expect(AppTokens.surfaceDark, equals(const Color(0xFF161817)));

    const allAssets = [
      Figma3DIcons.agreement,
      Figma3DIcons.atm,
      Figma3DIcons.bag,
      Figma3DIcons.bank,
      Figma3DIcons.briefcase,
      Figma3DIcons.calculator,
      Figma3DIcons.cards,
      Figma3DIcons.charts,
      Figma3DIcons.exchange,
      Figma3DIcons.hourglass,
      Figma3DIcons.lock,
      Figma3DIcons.money,
      Figma3DIcons.qr,
      Figma3DIcons.shield,
    ];
    expect(allAssets.toSet().length, equals(14));

    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: Wrap(
            children: [
              for (final a in allAssets) Figma3DIconBadge(asset: a, size: 32),
            ],
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.byType(Figma3DIconBadge), findsNWidgets(14));
  });

  testWidgets(
      'YesPOSProductsSheet renders categories, searches by SKU/name, and filters by category',
      (WidgetTester tester) async {
    final seenQueries = <Map<String, String>>[];
    final mockHttp = MockClient((req) async {
      if (req.url.path == '/yespos/products') {
        seenQueries.add(Map<String, String>.from(req.url.queryParameters));
        final q = (req.url.queryParameters['q'] ?? '').toLowerCase();
        final catId = req.url.queryParameters['category_id'];
        final allItems = <Map<String, dynamic>>[
          {
            'id': 101,
            'name': 'Mikado ананас 850ml',
            'sku': '10990',
            'barcode': '4780012345678',
            'classcode': '02008001001000001',
            'package_code': '1495086',
            'category_id': 10,
            'category_name': 'Ichimliklar',
            'description': 'Ananas sharbati',
            'price': 24000,
            'stock': 18,
            'low_stock': 5,
          },
          {
            'id': 201,
            'name': 'Qazi ichak kg',
            'sku': '10005',
            'barcode': '',
            'classcode': '01902001001080001',
            'package_code': '1381128',
            'category_id': 20,
            'category_name': 'Oziq-ovqat',
            'description': 'Yangi qazi',
            'price': 180000,
            'stock': 12,
            'low_stock': 2,
          },
        ];
        final filtered = allItems.where((it) {
          if (catId != null && '${it['category_id']}' != catId) return false;
          if (q.isNotEmpty) {
            final blob =
                '${it['name']} ${it['sku']} ${it['barcode']} ${it['classcode']}'
                    .toLowerCase();
            return blob.contains(q);
          }
          return true;
        }).toList();

        return http.Response.bytes(
          utf8.encode(jsonEncode({
            'configured': true,
            'synced_at': '2026-11-28 12:30',
            'prices_ready': true,
            'syncing': false,
            'last_error': '',
            'total_catalog_products': 2,
            'total_categories': 2,
            'in_stock_count': 2,
            'out_of_stock_count': 0,
            'matched_count': filtered.length,
            'page': 1,
            'limit': 50,
            'total_pages': 1,
            'has_more': false,
            'categories': [
              {'id': 10, 'parent': 0, 'name': 'Ichimliklar', 'product_count': 1},
              {'id': 20, 'parent': 0, 'name': 'Oziq-ovqat', 'product_count': 1},
            ],
            'items': filtered,
          })),
          200,
          headers: {'content-type': 'application/json; charset=utf-8'},
        );
      }
      return http.Response('{}', 200);
    });

    final api = HisobchiApiClient(
      baseUrl: 'https://hisobchi.okaposai.uz',
      accessToken: 'tok',
      httpClient: mockHttp,
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: YesPOSProductsSheet(
            api: api,
            showSnack: (_, {bool isError = false}) {},
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('YesPOS Mahsulotlar'), findsOneWidget);
    expect(find.text('Mikado ананас 850ml'), findsOneWidget);
    expect(find.text('Qazi ichak kg'), findsOneWidget);

    // Tap quick category chip "Ichimliklar (1)"
    await tester.tap(find.text('Ichimliklar (1)'));
    await tester.pumpAndSettle();
    expect(find.text('Mikado ананас 850ml'), findsOneWidget);
    expect(find.text('Qazi ichak kg'), findsNothing);
    expect(seenQueries.last['category_id'], equals('10'));

    // Reset to all categories and search by SKU "10005"
    await tester.tap(find.text('Barchasi'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), '10005');
    await tester.pump(const Duration(milliseconds: 350));
    await tester.pumpAndSettle();

    expect(find.text('Qazi ichak kg'), findsOneWidget);
    expect(find.text('Mikado ананас 850ml'), findsNothing);
    expect(seenQueries.last['q'], equals('10005'));
  });

  testWidgets(
      'HistorySessionsSheet paginates shifts with Oldingi and Keyingi controls',
      (WidgetTester tester) async {
    final seenOffsets = <String>[];
    final mockHttp = MockClient((req) async {
      if (req.url.path == '/history/sessions') {
        final offset = int.tryParse(req.url.queryParameters['offset'] ?? '0') ?? 0;
        final limit = int.tryParse(req.url.queryParameters['limit'] ?? '12') ?? 12;
        seenOffsets.add('$offset');
        final all = List.generate(15, (idx) {
          final id = 100 - idx;
          final day = (28 - idx).toString().padLeft(2, '0');
          return {
            'id': id,
            'report_date': '2026-11-$day',
            'status': idx == 0 ? 'open' : 'closed',
            'opening_balance': 500000,
            'expected_cash': 1200000,
            'actual_counted_cash': idx == 0 ? null : 1200000,
            'difference': idx == 0 ? null : 0,
            'created_at': '2026-11-$day 09:00',
            'closed_at': idx == 0 ? '' : '2026-11-$day 21:00',
            'shift_seq': 1,
            'shift_total': 1,
          };
        });
        final slice = all.skip(offset).take(limit).toList();
        return http.Response.bytes(
          utf8.encode(jsonEncode({
            'sessions': slice,
            'total': all.length,
            'limit': limit,
            'offset': offset,
            'page': (offset ~/ limit) + 1,
            'total_pages': 2,
            'has_more': offset + slice.length < all.length,
          })),
          200,
          headers: {'content-type': 'application/json; charset=utf-8'},
        );
      }
      return http.Response('{}', 200);
    });

    final api = HisobchiApiClient(
      baseUrl: 'https://hisobchi.okaposai.uz',
      accessToken: 'tok',
      httpClient: mockHttp,
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: HistorySessionsSheet(
            api: api,
            onOpenNakladnoyDetail: (_) async {},
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Smenalar arxivi (15 ta)'), findsOneWidget);
    expect(find.text('Sahifa 1 / 2'), findsOneWidget);
    expect(find.textContaining('2026-11-28'), findsOneWidget);

    await tester.tap(find.text('Keyingi'));
    await tester.pumpAndSettle();

    expect(seenOffsets, contains('12'));
    expect(find.text('Sahifa 2 / 2'), findsOneWidget);
    expect(find.textContaining('2026-11-16'), findsOneWidget);

    await tester.tap(find.text('Oldingi'));
    await tester.pumpAndSettle();
    expect(find.text('Sahifa 1 / 2'), findsOneWidget);
  });

  testWidgets(
      'PaymentModeSelector and NakladnoyListCard support Kassa payment mode',
      (WidgetTester tester) async {
    String selected = 'cash';
    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: StatefulBuilder(
          builder: (ctx, setLocal) => Scaffold(
            body: Column(
              children: [
                PaymentModeSelector(
                  selectedMode: selected,
                  onChanged: (m) => setLocal(() => selected = m),
                ),
                NakladnoyListCard(
                  item: const NakladnoyItem(
                    id: 1,
                    sessionId: 1,
                    displayNum: '#1',
                    supplierName: 'Nafis',
                    amount: 400000,
                    paymentMethod: 'kassa',
                    isDebt: false,
                    note: '',
                    hasPhoto: false,
                    inGroup: true,
                    createdAt: '2026-12-02 15:00',
                    timeHm: '15:00',
                  ),
                  onTap: () {},
                ),
              ],
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Kassa'), findsNWidgets(2));
    await tester.tap(find.text('Kassa').first);
    await tester.pumpAndSettle();

    expect(selected, equals('kassa'));
    expect(
      find.textContaining("kassaga qarz bo'lib qoladi"),
      findsOneWidget,
    );

    final summary = StatusSummary.fromJson({
      'session_id': 1,
      'report_date': '2026-12-02',
      'session_status': 'open',
      'opening_balance': 1000000,
      'main_cash_in': 0,
      'kassa_debt_today': 0,
      'kassa_repay_today': 0,
      'total_available_inflow': 1000000,
      'total_nakladnoy_spent': 0,
      'total_card_spent': 0,
      'total_transfer_spent': 0,
      'total_kassa_spent': 400000,
      'total_debt_nakladnoy': 0,
      'expected_cash': 1000000,
      'total_kassa_debt_outstanding': 400000,
      'all_unpaid_debt_count': 0,
      'all_unpaid_debt_total': 0,
      'group_info': {'nakladnoy': false, 'prixod': false, 'kassa': false},
      'cash_transactions': [],
      'nakladnoys': [],
    });
    expect(summary.totalKassaSpent, equals(400000));
    expect(summary.totalKassaDebtOutstanding, equals(400000));
    expect(summary.expectedCash, equals(1000000));
  });

  group('Shift payment breakdown', () {
    Map<String, dynamic> statusJson() => {
          'session_id': 7,
          'report_date': '2026-11-21',
          'session_status': 'open',
          'opening_balance': 1000000,
          'main_cash_in': 5000000,
          'kassa_debt_today': 0,
          'kassa_repay_today': 0,
          'expense_today': 50000,
          'total_available_inflow': 6000000,
          'total_nakladnoy_spent': 2200000,
          'total_card_spent': 700000,
          'total_transfer_spent': 0,
          'total_debt_nakladnoy': 250000,
          'expected_cash': 3750000,
          'total_kassa_debt_outstanding': 0,
          'all_unpaid_debt_count': 2,
          'all_unpaid_debt_total': 1750000,
          'group_info': const <String, dynamic>{},
          'cash_transactions': const [],
          'nakladnoys': [
            {
              'id': 11, 'session_id': 7, 'display_num': '#11 / 1',
              'supplier_name': 'NAFIS', 'amount': 1000000,
              'payment_method': 'cash', 'is_debt': false, 'note': '',
              'has_photo': false, 'in_group': true, 'created_at': '2026-11-20 10:00',
              'time_hm': '10:00', 'origin_date': '2026-11-20',
            },
            {
              'id': 15, 'session_id': 7, 'display_num': '#15 / 2',
              'supplier_name': 'OMBOR', 'amount': 400000,
              'payment_method': 'cash', 'is_debt': false, 'note': '',
              'has_photo': false, 'in_group': true, 'created_at': '2026-11-21 12:00',
              'time_hm': '12:00',
            },
          ],
          'payment_breakdown': {
            'today_cash': {'count': 1, 'total': 400000},
            'today_noncash': {'count': 0, 'total': 0},
            'old_debts': {
              'count': 2, 'total': 2500000, 'cash_total': 1800000,
              'noncash_total': 700000,
              'groups': [
                {
                  'date': '2026-11-20', 'count': 1, 'total': 1000000, 'cash_total': 1000000,
                  'items': [
                    {'id': 11, 'supplier': 'NAFIS', 'amount': 1000000, 'method': 'cash', 'partial': false},
                  ],
                },
                {
                  'date': '2026-11-15', 'count': 1, 'total': 1500000, 'cash_total': 800000,
                  'items': [
                    {'id': 9, 'supplier': 'QASSOB', 'amount': 800000, 'method': 'cash', 'partial': true},
                  ],
                },
              ],
            },
            'new_debts': {'count': 1, 'total': 250000},
            'expense': 50000,
            'cash_out_total': 2250000,
          },
        };

    test('parses breakdown and old-debt origin', () {
      final s = StatusSummary.fromJson(statusJson());
      final b = s.paymentBreakdown!;
      expect(b.oldDebtGroups.length, 2);
      expect(b.oldDebtCashTotal, 1800000);
      expect(b.cashOutTotal, 2250000);
      expect(s.nakladnoys.first.isOldDebtPayment, isTrue);
      expect(s.nakladnoys.last.isOldDebtPayment, isFalse);
      expect(shortDayLabel('2026-11-20', reportDate: '2026-11-21'), '20.11 (kecha)');
      expect(StatusSummary.fromJson({...statusJson(), 'payment_breakdown': {}})
          .paymentBreakdown, isNull);
    });

    testWidgets('Hisoblash sheet sums tapped rows across tabs', (tester) async {
      SharedPreferences.setMockInitialValues({});
      final api = HisobchiApiClient(
        baseUrl: 'https://hisobchi.domen.uz',
        accessToken: 'test-token',
        httpClient: MockClient((req) async => http.Response(
              jsonEncode({
                'items': [
                  {
                    'id': 30, 'session_id': 5, 'display_num': '#30',
                    'supplier_name': 'ACTIVE', 'amount': 540000,
                    'payment_method': 'cash', 'is_debt': true, 'note': '',
                    'has_photo': false, 'in_group': true,
                    'created_at': '2026-11-19 09:00', 'time_hm': '09:00',
                    'report_date': '2026-11-19',
                  },
                ],
              }),
              200,
              headers: {'content-type': 'application/json'},
            )),
      );
      final s = StatusSummary.fromJson(statusJson());
      await tester.pumpWidget(MaterialApp(
        theme: buildAppTheme(Brightness.light),
        home: Scaffold(body: SelectionSumSheet(summary: s, api: api)),
      ));
      await tester.pumpAndSettle();
      expect(find.text('Hech narsa tanlanmagan'), findsOneWidget);
      await tester.tap(find.text('NAFIS'));
      await tester.tap(find.text('OMBOR'));
      await tester.pump();
      expect(find.text('1 400 000'), findsOneWidget);
      expect(find.text('2 ta tanlandi'), findsOneWidget);
      await tester.tap(find.textContaining('Qarzlar'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('ACTIVE'));
      await tester.pump();
      expect(find.text('1 940 000'), findsOneWidget);
      expect(find.text('Qarz: 540 000'), findsOneWidget);
    });

    testWidgets('card shows formula and expands a day group', (tester) async {
      final s = StatusSummary.fromJson(statusJson());
      await tester.pumpWidget(MaterialApp(
        theme: buildAppTheme(Brightness.light),
        home: Scaffold(
          body: SingleChildScrollView(child: PaymentBreakdownCard(summary: s)),
        ),
      ));
      expect(find.text('Pul qayerga ketdi'), findsOneWidget);
      expect(find.text('2 250 000'), findsOneWidget);
      expect(find.text('3 750 000'), findsOneWidget);
      expect(find.textContaining('20.11 (kecha) nakladnoylari'), findsOneWidget);
      expect(find.textContaining('QASSOB'), findsNothing);
      await tester.tap(find.textContaining('15.11 nakladnoylari'));
      await tester.pumpAndSettle();
      expect(find.textContaining('QASSOB · #9 (qisman)'), findsOneWidget);
    });
  });

  testWidgets('staff report sheet lists who did what per period', (tester) async {
    final api = HisobchiApiClient(baseUrl: 'https://hisobchi.domen.uz');
    final asked = <String>[];
    Map<String, dynamic> rep(String preset) => {
          'date_from': '2026-12-05',
          'date_to': '2026-12-05',
          'staff': [
            {
              'user_id': 801,
              'name': preset == 'today' ? 'Olimjon kassir' : 'Sardor',
              'role': 'kassir',
              'nakladnoy_count': 2,
              'nakladnoy_total': 1600000,
              'by_method': {
                'cash': {'count': 1, 'total': 1000000},
                'debt': {'count': 1, 'total': 600000},
              },
              'debts_paid_count': 1,
              'debts_paid_total': 600000,
              'cash_ops': {
                'main': {'count': 1, 'total': 3000000},
              },
              'last_activity': '2026-12-05 14:20',
            },
          ],
          'totals': {
            'nakladnoy_count': 2,
            'nakladnoy_total': 1600000,
            'debts_paid_count': 1,
            'debts_paid_total': 600000,
          },
        };
    await tester.pumpWidget(MaterialApp(
      theme: buildAppTheme(Brightness.light),
      home: Scaffold(
        body: StaffReportSheet(
          api: api,
          loader: (p) async {
            asked.add(p);
            return rep(p);
          },
        ),
      ),
    ));
    await tester.pumpAndSettle();
    expect(find.text('Olimjon kassir'), findsOneWidget);
    expect(find.text('Kassir'), findsOneWidget);
    expect(find.text('Nakladnoy yubordi • 2 ta'), findsOneWidget);
    expect(find.text('Naqd 1 · Qarzga 1'), findsOneWidget);
    expect(find.text("Qarz to'ladi • 1 ta"), findsOneWidget);
    expect(find.text('Pul oldim • 1 ta'), findsOneWidget);
    await tester.tap(find.text('Kecha'));
    await tester.pumpAndSettle();
    expect(asked, ['today', 'yesterday']);
    expect(find.text('Sardor'), findsOneWidget);
  });

  testWidgets('close-day check: plain confirm vs risky close anyway',
      (tester) async {
    CloseDayDecision? got;
    Future<void> open(Map<String, dynamic> preview) async {
      await tester.pumpWidget(MaterialApp(
        theme: buildAppTheme(Brightness.light),
        home: Builder(
          builder: (ctx) => Scaffold(
            body: TextButton(
              onPressed: () async =>
                  got = await showCloseDayCheckDialog(ctx, preview),
              child: const Text('open'),
            ),
          ),
        ),
      ));
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
    }

    await open({
      'expected_cash': 600000,
      'actual_counted_cash': 600000,
      'difference': 0,
      'warnings': <String>[],
      'staff': <Map<String, dynamic>>[],
    });
    expect(find.text('Smenani yopasizmi?'), findsOneWidget);
    await tester.tap(find.text('Ha, yopish'));
    await tester.pumpAndSettle();
    expect(got?.confirmedRisk, isFalse);

    got = null;
    await open({
      'expected_cash': -1400000,
      'actual_counted_cash': 0,
      'difference': 1400000,
      'warnings': ['Qolishi kerak summa manfiy', 'Farq katta'],
      'staff': [
        {
          'name': 'Sardor',
          'nakladnoy_count': 1,
          'nakladnoy_total': 1000000,
          'cash_in': 0,
          'cash_out': 0,
        }
      ],
    });
    expect(find.text('Diqqat: tekshiring!'), findsOneWidget);
    expect(find.text('• Farq katta'), findsOneWidget);
    expect(find.textContaining('Sardor: 1 ta nakladnoy'), findsOneWidget);
    await tester.tap(find.text('Orqaga, tuzataman'));
    await tester.pumpAndSettle();
    expect(got, isNull);
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Baribir yopish'));
    await tester.pumpAndSettle();
    expect(got?.confirmedRisk, isTrue);
  });

  group('Amallar order and Dashboard recent actions', () {
    Map<String, dynamic> nak(int id, String sup, num amt, String created,
            {bool debt = false, String? origin, String? paidAt, String? by, String? paidBy}) =>
        {
          'id': id, 'session_id': 7, 'display_num': '#$id', 'supplier_name': sup,
          'amount': amt, 'payment_method': 'cash', 'is_debt': debt, 'note': '',
          'has_photo': false, 'in_group': false, 'created_at': created,
          'time_hm': created.substring(11), 'origin_date': origin,
          'paid_at': paidAt, 'created_by_name': by, 'paid_by_name': paidBy,
        };
    final s = StatusSummary.fromJson({
      'session_id': 7, 'report_date': '2026-11-21', 'session_status': 'open',
      'opening_balance': 0, 'main_cash_in': 3000000, 'kassa_debt_today': 0,
      'kassa_repay_today': 0, 'total_available_inflow': 3000000,
      'total_nakladnoy_spent': 1400000, 'expected_cash': 1550000,
      'total_kassa_debt_outstanding': 0, 'group_info': const <String, dynamic>{},
      'expense_today': 50000, 'total_card_spent': 0, 'total_transfer_spent': 0,
      'total_debt_nakladnoy': 700000, 'all_unpaid_debt_count': 1,
      'all_unpaid_debt_total': 700000,
      'cash_transactions': [
        {'id': 3, 'session_id': 7, 'amount': 3000000, 'source_type': 'main', 'note': '',
         'created_at': '2026-11-21 09:00', 'time_hm': '09:00', 'created_by_name': 'Sardor'},
        {'id': 4, 'session_id': 7, 'amount': 50000, 'source_type': 'expense', 'note': 'non',
         'created_at': '2026-11-21 13:30', 'time_hm': '13:30'},
      ],
      'nakladnoys': [
        nak(11, 'NAFIS', 1000000, '2026-11-20 10:00',
            origin: '2026-11-20', paidAt: '2026-11-21 13:00', by: 'Olim', paidBy: 'Sardor'),
        nak(15, 'OMBOR', 400000, '2026-11-21 12:00', by: 'Olim'),
        nak(16, 'QASSOB', 700000, '2026-11-21 14:00', debt: true, by: 'Olim'),
      ],
    });

    test('old debts paid today come first in Amallar', () {
      final list = [...s.nakladnoys]..sort(compareAmallarDefault);
      expect(list.map((n) => n.id), [11, 16, 15]);
    });

    test('recent actions merge nakladnoys, debt payments and cash ops', () {
      final r = buildRecentActions(s);
      expect(r.map((a) => a.title), [
        'Nakladnoy — QASSOB',
        'Xarajat',
        "Qarz to'landi — NAFIS",
        'Nakladnoy — OMBOR',
        'Pul oldim',
      ]);
      expect(r[2].who, 'Sardor');
      expect(r[2].detail, '20.11 qarzi');
      expect(r[0].kind, RecentKind.debtTaken);
      expect(buildRecentActions(s, limit: 2).length, 2);
    });

    testWidgets('dashboard card shows the last actions', (tester) async {
      await tester.pumpWidget(MaterialApp(
        theme: buildAppTheme(Brightness.light),
        home: Scaffold(
          body: SingleChildScrollView(
            child: RecentActionsCard(summary: s, onOpenAll: () {}),
          ),
        ),
      ));
      expect(find.text('Oxirgi amallar'), findsOneWidget);
      expect(find.text("Qarz to'landi — NAFIS"), findsOneWidget);
      expect(find.text('13:00 • 20.11 qarzi • Sardor'), findsOneWidget);
      expect(find.text('+3 000 000'), findsOneWidget);
      expect(find.text('Barchasi'), findsOneWidget);
    });
  });

  testWidgets('AmallarAllModeStatsCard shows breakdown pills and filters on tap',
      (tester) async {
    String? pickedFilter;
    final items = <NakladnoyItem>[
      const NakladnoyItem(
        id: 1,
        sessionId: 1,
        displayNum: '#1',
        supplierName: 'Nafis',
        amount: 500000,
        paymentMethod: 'cash',
        isDebt: false,
        note: '',
        hasPhoto: false,
        inGroup: true,
        createdAt: '2026-12-06 10:00',
        timeHm: '10:00',
      ),
      const NakladnoyItem(
        id: 2,
        sessionId: 1,
        displayNum: '#2',
        supplierName: 'Eski Qarz Naqd',
        amount: 400000,
        paymentMethod: 'cash',
        isDebt: false,
        note: "Qarz (2026-12-04) to'landi",
        hasPhoto: false,
        inGroup: true,
        createdAt: '2026-12-06 10:10',
        timeHm: '10:10',
        originDate: '2026-12-04',
      ),
      const NakladnoyItem(
        id: 3,
        sessionId: 1,
        displayNum: '#3',
        supplierName: 'By Malika',
        amount: 300000,
        paymentMethod: 'card',
        isDebt: false,
        note: "Qarz (2026-12-03) to'landi",
        hasPhoto: false,
        inGroup: true,
        createdAt: '2026-12-06 10:15',
        timeHm: '10:15',
        originDate: '2026-12-03',
      ),
      const NakladnoyItem(
        id: 4,
        sessionId: 1,
        displayNum: '#4',
        supplierName: 'Non Oka',
        amount: 200000,
        paymentMethod: 'kassa',
        isDebt: false,
        note: '',
        hasPhoto: false,
        inGroup: true,
        createdAt: '2026-12-06 10:30',
        timeHm: '10:30',
      ),
    ];

    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: AmallarAllModeStatsCard(
            items: items,
            onSelectFilter: (m) => pickedFilter = m,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text("To'lov turlari statistikasi"), findsOneWidget);
    expect(find.text('4 ta • 1 400 000'), findsOneWidget);
    expect(find.text('Naqd: 2 ta • 900 000 (64%)'), findsOneWidget);
    expect(find.text('Karta: 1 ta • 300 000 (21%)'), findsOneWidget);
    expect(find.text('Kassa: 1 ta • 200 000 (14%)'), findsOneWidget);

    expect(find.text('Bugungi naqd'), findsOneWidget);
    expect(find.text('1 ta • 500 000'), findsOneWidget);
    expect(find.text("Eski qarz to'landi (naqd)"), findsOneWidget);
    expect(find.text('1 ta • 400 000'), findsOneWidget);
    expect(
      find.text(
        '+ Naqdsiz eski qarz: 1 ta • 300 000 (jami eski qarz: 2 ta • 700 000)',
      ),
      findsOneWidget,
    );
    expect(find.text('Umumiy naqd'), findsOneWidget);
    expect(find.text('2 ta • 900 000'), findsOneWidget);
    expect(find.text('Umumiy jami'), findsOneWidget);
    expect(find.text("4 ta • 1 400 000 so'm"), findsOneWidget);

    await tester.tap(find.text('Karta: 1 ta • 300 000 (21%)'));
    await tester.pump();
    expect(pickedFilter, equals('card'));

    await tester.tap(find.text("Eski qarz to'landi (naqd)"));
    await tester.pump();
    expect(pickedFilter, equals('old_debt'));
  });

  testWidgets(
      'Origin-day settled-later debts show Qarz edi -> paid date badge and stats filter',
      (tester) async {
    String? pickedFilter;
    final settledItem = const NakladnoyItem(
      id: 319,
      sessionId: 15,
      displayNum: '#319 / 2',
      supplierName: 'Mirzaolim',
      amount: 1375000,
      paymentMethod: 'cash',
      isDebt: false,
      note: "Qarz (2026-12-02) to'landi",
      hasPhoto: false,
      inGroup: true,
      createdAt: '2026-12-02 13:15',
      timeHm: '13:15',
      reportDate: '2026-12-02',
      paidOnDate: '2026-12-03',
      isSettledLaterDebt: true,
    );
    final todayCashItem = const NakladnoyItem(
      id: 317,
      sessionId: 14,
      displayNum: '#317 / 1',
      supplierName: 'Bugungi Naqd',
      amount: 625000,
      paymentMethod: 'cash',
      isDebt: false,
      note: '',
      hasPhoto: false,
      inGroup: true,
      createdAt: '2026-12-02 10:00',
      timeHm: '10:00',
      reportDate: '2026-12-02',
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: buildAppTheme(Brightness.dark),
        home: Scaffold(
          body: ListView(
            children: [
              AmallarAllModeStatsCard(
                items: [todayCashItem, settledItem],
                onSelectFilter: (m) => pickedFilter = m,
              ),
              NakladnoyListCard(
                item: settledItem,
                onTap: () {},
              ),
            ],
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // Settled-later debt must NOT inflate today's cash count/amount
    expect(find.text('Naqd: 1 ta • 625 000 (31%)'), findsOneWidget);
    expect(
      find.text("Qarz edi (to'landi): 1 ta • 1 375 000 (69%)"),
      findsOneWidget,
    );
    expect(find.text("Qarz edi → keyin to'landi"), findsOneWidget);
    expect(
      find.text("↳ 03.12 da to'landi: 1 ta (1 375 000)"),
      findsOneWidget,
    );
    expect(find.text('Qarz edi · 03.12'), findsOneWidget);
    expect(find.text("Qarz edi → 03.12 da to'landi (Naqd)"), findsOneWidget);

    await tester.tap(find.text("Qarz edi → keyin to'landi"));
    await tester.pump();
    expect(pickedFilter, equals('paid_later'));
  });
}
