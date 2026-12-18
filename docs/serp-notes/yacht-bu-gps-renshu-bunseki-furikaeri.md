# SERP分析メモ: ヨット部 GPS 練習 振り返り（slug: yacht-bu-gps-renshu-bunseki-furikaeri）

作成日: 2026-12-18 / レーン: P（部員向け定番・練習）/ 類型: 部員向け（進路・観戦・就活のいずれにも属さない練習系）/ cta: sponsor

## KW選定理由
- 狙いKW: 「ヨット 練習 GPS 分析」「ヨット部 GPS 航跡 振り返り」
- keyword-inventory.md のP群（P1〜P27）は既存記事でほぼ消化済み。未カバーの練習系テーマとして新規に選定（既存`yacht-bu-renshu-nisshi-furikaeri-kakikata`は記録ノートの書き方で、GPS計測の機材・見方は未カバー）。
- 既存記事内のGPS/アプリ言及は、免許・日焼け・気象など別文脈のみ（grepで確認）。カニバリなし。

## SERP確認（WebSearch 2026-12-18、「ヨット 練習 GPS ログ 分析 セーリング 軌跡 アプリ」）
上位の顔ぶれ:
1. GitHub: SAILVIZ（GPSログ可視化のモックサイト。実用アプリではない）
2. App Store: Sailing Analyzer（iOS、無料・広告あり）
3. 登山・サイクリング・自動車向けの汎用GPSログツール群（轍、軌跡、GPS/GPXビューア、Racing Analyzer等）

## 共通点（検索意図の正解）
- 航跡を記録し、速度・距離・タック回数・風に対する角度・VMGを見るツールの紹介。
- 日本語で、部活動・練習の進め方まで書いたまとまった解説記事はSERP上に見当たらない。

## 欠けている要素（差別化点）
- 大学ヨット部の練習フロー（帰港後10分の振り返り手順、スキッパー/クルーでの共有）に落とした解説。
- スマホと専用機器の精度差・防水・固定位置の注意（SailTactician記事）。
- 国内の公開論文（コーチング学研究27巻1号）に基づく「タッキングを数字で見る」観点。
- 大会でのGPS使用（RRS規則41と帆走指示書による変更）の確認方法。
- 自サイトの一次データ（/results/ /calendar/ /regions/ /regions/kanto/）との接続。

## 使用した一次・準一次情報
- App Store「Sailing Analyzer」: 機能・価格・注意書きを取得（無料・広告含む、iOS 15.0以降、4区分集計、最大6ログ比較、CSV入出力、精度低下の注意、データは端末内保存）。
- J-STAGE コーチング学研究 27(1) 2013 抄録: レーザーラジアル級、13名、弱風2〜4m/s・中風4〜6m/s、艇速差 弱風5.3%・中風2.8%、ロールタッキングが所要時間短・距離と艇速大。GPS機種・サンプリングは抄録に記載なし。
- SailTactician比較記事（販売関連の情報源として注意書き付きで使用）: Atlas 2 25Hz／iPhone約1秒に1回／ProStart 4Hz、防水・固定の注意、費用表（Atlas 2 1,249ドル）。
- RRS 2025-2028 規則41（US Sailingの掲載ページで本文確認。公式日本語訳は未確認）。
- パールレース帆走指示書（規則41の変更例。外洋レースの事例と明記）。

## 一次情報バンク（docs/primary-sources/）
- yachtmaniaリポには docs/primary-sources/ が存在しないため、取材の声・相談件数等は使用せず、一般論は「一般的には」「〜という使い方が考えられます」と明示。

## 内部リンク
- 一次データ: /results/index.html, /calendar/index.html, /regions/index.html, /regions/kanto/index.html
- 記事: yacht-bu-lifejacket-erabikata, yacht-bu-necchusho-taisaku, yacht-tacking-jibing-kotsu, yacht-start-kotsu, yacht-kazamuki-handan-kotsu, yacht-heel-control-kotsu, yacht-bu-renshu-nisshi-furikaeri-kakikata, daigaku-yacht-taikai-youkou-shiori-mikata, yacht-race-rule-kiso
