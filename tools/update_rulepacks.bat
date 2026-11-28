@echo off
rem SecMask ルールパックの定期更新（インターネット接続PCのタスクスケジューラから実行）
rem パスは環境に合わせて変更してください。
setlocal
chcp 65001 > nul
cd /d %~dp0\..
call .venv\Scripts\activate.bat

set OUT=\\fileserver\secmask\rulepacks\
set KEY=D:\secmask_keys\pack.pem

python tools\build_rulepack.py build --pack-id public --name "公開データ" --gitleaks auto --jmnedict auto --sign-key %KEY% --gzip --out %OUT% || exit /b 1
rem 法人番号データは手動ダウンロードしたファイルを使う場合に有効化
rem python tools\build_rulepack.py build --pack-id houjin --name "法人名" --houjin D:\data\00_zenkoku_all.zip --sign-key %KEY% --gzip --out %OUT%
rem 組織辞書
rem python tools\build_rulepack.py build --pack-id org --name "組織辞書" --org-csv D:\data\顧客一覧.csv:顧客名:CUSTOMER --sign-key %KEY% --out %OUT%
exit /b 0
