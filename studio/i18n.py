# -*- coding: utf-8 -*-
"""界面多语言：中文为基准（代码里写中文原文），其余语言按 key 查表。

只翻译界面文案，不改变软件功能，也不影响「文本语言」下拉（合成用语言）。
"""
from __future__ import annotations

from .i18n_zh2x import TABLES as _ZH2X

LANGS = [
    ("简体中文", "zh"),
    ("English", "en"),
    ("한국어", "ko"),
    ("日本語", "ja"),
    ("Русский", "ru"),
]

# 各语言对应字体族（日/韩需要专门字形，否则会出现方块）
FONTS = {
    "zh": ("Microsoft YaHei UI", "Microsoft YaHei"),
    "en": ("Segoe UI", "Microsoft YaHei UI"),
    "ko": ("Malgun Gothic", "Segoe UI"),
    "ja": ("Yu Gothic UI", "Meiryo"),
    "ru": ("Segoe UI", "Arial"),
}

_STR = {
    "en": {
        "nav.design": "Voice Design",
        "nav.clone": "Voice Clone",
        "nav.preset": "Preset Voices",
        "nav.models": "Models",
        "nav.history": "Library",
        "nav.settings": "Settings",
        "nav.about": "About",
        "brand.sub": "Desktop Studio",
        "side.localModels": "Local models",
        "side.ready": "{a}/{b} ready",
        "side.missing": "{a}/{b} missing",
        "side.freeVram": "Free VRAM",
        "side.gpu.none": "No NVIDIA GPU found",
        "side.vram": "VRAM {a} / {b} GB",
        "status.ready": "Ready — type some text, then hit Generate",
        "status.engine.idle": "Engine: idle (VRAM freed)",
        "status.engine.loaded": "Engine: {a} loaded · {b}",

        "page.design.title": "Voice Design",
        "page.design.desc": "Describe a voice in words and create it from scratch",
        "page.clone.title": "Voice Clone",
        "page.clone.desc": "Use a reference clip to copy its timbre and delivery",
        "page.preset.title": "Preset Voices",
        "page.preset.desc": "Official built-in voices with emotion control — fastest and most stable",
        "page.models.title": "Models",
        "page.models.desc": "All model files stay on this machine; nothing is downloaded or uploaded",
        "page.settings.title": "Settings",
        "page.settings.desc": "Theme, output folder, sampling parameters and author info",
        "page.about.title": "About",
        "page.history.title": "Library",
        "page.history.desc": "Every generated clip is here — play, save as, export MP3",

        "label.text": "Text",
        "label.language": "Language",
        "label.instruct": "Voice description",
        "label.refText": "Reference text",
        "label.emotion": "Emotion / style (optional)",
        "label.speaker": "Voice",
        "label.params": "Current parameters",
        "label.tune": "Adjust",
        "label.result": "Output",
        "label.tips": "Tips",
        "label.refAudio": "Reference audio",
        "label.storage": "Storage location",
        "label.genModels": "Speech models",
        "label.missing": "If a model is missing",
        "label.uiLang": "Interface language",

        "btn.generate": "Generate",
        "btn.clone": "Clone voice",
        "btn.synth": "Synthesize",
        "btn.save": "Save & apply",
        "btn.reset": "Reset",
        "btn.refresh": "Refresh",
        "btn.openDir": "Open folder",
        "btn.clear": "Clear",
        "btn.modelDir": "Open model folder",
        "btn.about": "About",

        "cnt.chars": "{a} chars · about {b} s of speech",
        "model.installed": "installed",
        "model.inUse": "in use",
        "model.notInstalled": "not installed",

        "set.basic": "Basics & look",
        "set.sample": "Sampling",
        "set.author": "Author",
        "set.outDir": "Output & default language",
        "set.theme": "Theme",
        "set.env": "Environment",
        "set.behavior": "Behavior",
        "set.chooseDir": "Choose folder",
    },
    "ko": {
        "nav.design": "음성 설계",
        "nav.clone": "음성 복제",
        "nav.preset": "프리셋 음색",
        "nav.models": "모델",
        "nav.history": "보관함",
        "nav.settings": "설정",
        "nav.about": "정보",
        "brand.sub": "데스크톱 스튜디오",
        "side.localModels": "로컬 모델",
        "side.ready": "{a}/{b} 준비됨",
        "side.missing": "{a}/{b} 누락",
        "side.freeVram": "VRAM 해제",
        "side.gpu.none": "NVIDIA GPU를 찾을 수 없음",
        "side.vram": "VRAM {a} / {b} GB",
        "status.ready": "준비됨 — 텍스트를 입력하고 생성을 누르세요",
        "status.engine.idle": "엔진: 유휴 (VRAM 해제됨)",
        "status.engine.loaded": "엔진: {a} 로드됨 · {b}",

        "page.design.title": "음성 설계",
        "page.design.desc": "말로 음색을 설명하면 새로운 목소리를 만듭니다",
        "page.clone.title": "음성 복제",
        "page.clone.desc": "참조 오디오로 음색과 말투를 복제합니다",
        "page.preset.title": "프리셋 음색",
        "page.preset.desc": "공식 내장 음색, 감정 제어 지원 — 가장 빠르고 안정적",
        "page.models.title": "모델",
        "page.models.desc": "모델 파일은 모두 로컬에 있으며 다운로드나 업로드가 없습니다",
        "page.settings.title": "설정",
        "page.settings.desc": "테마, 출력 폴더, 샘플링 파라미터와 제작자 정보",
        "page.about.title": "정보",
        "page.history.title": "보관함",
        "page.history.desc": "생성한 음성은 모두 여기에 — 재생, 다른 이름 저장, MP3 내보내기",

        "label.text": "텍스트",
        "label.language": "언어",
        "label.instruct": "음색 설명",
        "label.refText": "참조 텍스트",
        "label.emotion": "감정 / 스타일 (선택)",
        "label.speaker": "음색",
        "label.params": "현재 파라미터",
        "label.tune": "조정",
        "label.result": "생성 결과",
        "label.tips": "사용 팁",
        "label.refAudio": "참조 오디오",
        "label.storage": "저장 위치",
        "label.genModels": "음성 생성 모델",
        "label.missing": "모델이 없을 때",
        "label.uiLang": "인터페이스 언어",

        "btn.generate": "생성",
        "btn.clone": "음성 복제",
        "btn.synth": "합성",
        "btn.save": "저장 및 적용",
        "btn.reset": "초기화",
        "btn.refresh": "새로고침",
        "btn.openDir": "폴더 열기",
        "btn.clear": "지우기",
        "btn.modelDir": "모델 폴더 열기",
        "btn.about": "정보",

        "cnt.chars": "{a}자 · 약 {b}초 분량",
        "model.installed": "설치됨",
        "model.inUse": "사용 중",
        "model.notInstalled": "미설치",

        "set.basic": "기본 및 모양",
        "set.sample": "샘플링",
        "set.author": "제작자",
        "set.outDir": "출력 및 기본 언어",
        "set.theme": "테마",
        "set.env": "환경",
        "set.behavior": "동작",
        "set.chooseDir": "폴더 선택",
    },
    "ja": {
        "nav.design": "音声デザイン",
        "nav.clone": "音声クローン",
        "nav.preset": "プリセット音色",
        "nav.models": "モデル",
        "nav.history": "ライブラリ",
        "nav.settings": "設定",
        "nav.about": "情報",
        "brand.sub": "デスクトップスタジオ",
        "side.localModels": "ローカルモデル",
        "side.ready": "{a}/{b} 準備完了",
        "side.missing": "{a}/{b} 不足",
        "side.freeVram": "VRAM 解放",
        "side.gpu.none": "NVIDIA GPU が見つかりません",
        "side.vram": "VRAM {a} / {b} GB",
        "status.ready": "準備完了 — テキストを入力して生成を押してください",
        "status.engine.idle": "エンジン：待機中（VRAM 解放済み）",
        "status.engine.loaded": "エンジン：{a} 読み込み済み · {b}",

        "page.design.title": "音声デザイン",
        "page.design.desc": "言葉で音色を描写して、新しい声を作ります",
        "page.clone.title": "音声クローン",
        "page.clone.desc": "参照音声から声質と話し方を複製します",
        "page.preset.title": "プリセット音色",
        "page.preset.desc": "公式プリセット音色、感情制御対応 — 最も速く安定",
        "page.models.title": "モデル",
        "page.models.desc": "モデルはすべてローカルに保存され、ダウンロードや送信は行いません",
        "page.settings.title": "設定",
        "page.settings.desc": "テーマ、出力先、サンプリング設定、作者情報",
        "page.about.title": "情報",
        "page.history.title": "ライブラリ",
        "page.history.desc": "生成した音声はすべてここに — 再生、別名保存、MP3 書き出し",

        "label.text": "テキスト",
        "label.language": "言語",
        "label.instruct": "音色の説明",
        "label.refText": "参照テキスト",
        "label.emotion": "感情 / スタイル（任意）",
        "label.speaker": "音色",
        "label.params": "現在のパラメータ",
        "label.tune": "調整",
        "label.result": "生成結果",
        "label.tips": "ヒント",
        "label.refAudio": "参照音声",
        "label.storage": "保存場所",
        "label.genModels": "音声生成モデル",
        "label.missing": "モデルが見つからない場合",
        "label.uiLang": "表示言語",

        "btn.generate": "生成",
        "btn.clone": "音声を複製",
        "btn.synth": "合成",
        "btn.save": "保存して適用",
        "btn.reset": "初期化",
        "btn.refresh": "更新",
        "btn.openDir": "フォルダを開く",
        "btn.clear": "クリア",
        "btn.modelDir": "モデルフォルダを開く",
        "btn.about": "情報",

        "cnt.chars": "{a} 文字 · 約 {b} 秒",
        "model.installed": "インストール済み",
        "model.inUse": "使用中",
        "model.notInstalled": "未インストール",

        "set.basic": "基本と外観",
        "set.sample": "サンプリング",
        "set.author": "作者",
        "set.outDir": "出力と既定の言語",
        "set.theme": "テーマ",
        "set.env": "環境",
        "set.behavior": "動作",
        "set.chooseDir": "フォルダを選択",
    },
    "ru": {
        "nav.design": "Дизайн голоса",
        "nav.clone": "Клонирование",
        "nav.preset": "Готовые голоса",
        "nav.models": "Модели",
        "nav.history": "Библиотека",
        "nav.settings": "Настройки",
        "nav.about": "О программе",
        "brand.sub": "Настольная студия",
        "side.localModels": "Локальные модели",
        "side.ready": "{a}/{b} готовы",
        "side.missing": "{a}/{b} нет",
        "side.freeVram": "Освободить VRAM",
        "side.gpu.none": "Видеокарта NVIDIA не найдена",
        "side.vram": "VRAM {a} / {b} ГБ",
        "status.ready": "Готово — введите текст и нажмите «Создать»",
        "status.engine.idle": "Движок: свободен (VRAM освобождена)",
        "status.engine.loaded": "Движок: {a} загружен · {b}",

        "page.design.title": "Дизайн голоса",
        "page.design.desc": "Опишите голос словами — и он будет создан",
        "page.clone.title": "Клонирование голоса",
        "page.clone.desc": "Копирует тембр и манеру речи из образца",
        "page.preset.title": "Готовые голоса",
        "page.preset.desc": "Официальные голоса с управлением эмоцией — быстрее всего",
        "page.models.title": "Модели",
        "page.models.desc": "Модели хранятся локально: ничего не скачивается и не отправляется",
        "page.settings.title": "Настройки",
        "page.settings.desc": "Тема, папка вывода, параметры сэмплинга и сведения об авторе",
        "page.about.title": "О программе",
        "page.history.title": "Библиотека",
        "page.history.desc": "Все созданные записи здесь — прослушать, сохранить, экспорт в MP3",

        "label.text": "Текст",
        "label.language": "Язык",
        "label.instruct": "Описание голоса",
        "label.refText": "Текст образца",
        "label.emotion": "Эмоция / стиль (необязательно)",
        "label.speaker": "Голос",
        "label.params": "Текущие параметры",
        "label.tune": "Настроить",
        "label.result": "Результат",
        "label.tips": "Подсказки",
        "label.refAudio": "Аудио образца",
        "label.storage": "Расположение",
        "label.genModels": "Модели синтеза",
        "label.missing": "Если модели нет",
        "label.uiLang": "Язык интерфейса",

        "btn.generate": "Создать",
        "btn.clone": "Клонировать",
        "btn.synth": "Синтез",
        "btn.save": "Сохранить",
        "btn.reset": "Сброс",
        "btn.refresh": "Обновить",
        "btn.openDir": "Открыть папку",
        "btn.clear": "Очистить",
        "btn.modelDir": "Открыть папку моделей",
        "btn.about": "О программе",

        "cnt.chars": "{a} симв. · около {b} с речи",
        "model.installed": "установлена",
        "model.inUse": "используется",
        "model.notInstalled": "не установлена",

        "set.basic": "Основное и вид",
        "set.sample": "Сэмплинг",
        "set.author": "Автор",
        "set.outDir": "Вывод и язык по умолчанию",
        "set.theme": "Тема",
        "set.env": "Среда",
        "set.behavior": "Поведение",
        "set.chooseDir": "Выбрать папку",
    },
}

_EXTRA = {
    "en": {
        "set.defaultLang": "Default language",
        "set.checkAuto": "Play automatically after generating",
        "set.checkKeep": "Keep the model loaded (frees VRAM only when switching mode)",
        "set.modelDir": "Show model folder",
        "set.aboutBtn": "About",
        "set.langDone": "Interface language changed",
        "set.busyLang": "Generating — switch language after this run finishes",
        "set.uiLangHint": "Changes interface text only; synthesis language and results stay the same",
        "page.about.desc": "Version, features and author",
        "btn.chooseFile": "Choose file",

        "voice.title": "Clone presets",
        "voice.count": "{a} saved",
        "voice.new": "+ New voice",
        "voice.import": "Import audio",
        "voice.inUse": "In use",
        "voice.meta": "{a} · {b} samples",
        "voice.meta1": "{a} · 1 sample",
        "voice.hint": "Click a card to load its audio, reference text and language at once.",
        "voice.empty": "No voices yet — save a reference clip to start.",
        "voice.edit": "Edit voice",
        "voice.create": "New voice",
        "voice.editDesc": "Update this voice's profile and samples.",
        "voice.name": "Name",
        "voice.desc": "Description (optional)",
        "voice.lang": "Language",
        "voice.main": "Primary sample",
        "voice.addSample": "+  Add sample",
        "voice.textPh": "What is said in this clip (optional; enables ICL mode)",
        "voice.sampleNote": "One clip under 30 s works best; each sample is stored separately and the starred one is used for synthesis.",
        "voice.save": "Save changes",
        "voice.createBtn": "Create voice",
        "voice.cancel": "Cancel",
        "voice.delAsk": "Delete “{a}”? The {b} sample file(s) inside the library will be removed too.",
        "voice.applied": "Voice applied: {a}",
        "voice.errName": "Name cannot be empty",
        "voice.errSample": "At least one reference clip is required",
        "voice.errFile": "File not found",
        "voice.errFormat": "Unsupported format — use wav / mp3 / flac / m4a",
        "voice.errRead": "This audio cannot be read — try another file",
        "voice.errLong": "Clip is too long — trim it to 3–15 seconds",
    },
    "ko": {
        "set.defaultLang": "기본 언어",
        "set.checkAuto": "생성 후 자동 재생",
        "set.checkKeep": "모델을 계속 로드 상태로 유지 (모드 전환 시에만 VRAM 해제)",
        "set.modelDir": "모델 폴더 보기",
        "set.aboutBtn": "정보",
        "set.langDone": "인터페이스 언어가 변경되었습니다",
        "set.busyLang": "생성 중입니다 — 이번 작업이 끝난 뒤 언어를 바꾸세요",
        "set.uiLangHint": "인터페이스 문구만 바뀌며 합성 언어와 결과는 그대로입니다",
        "page.about.desc": "버전, 기능 및 제작자",
        "btn.chooseFile": "파일 선택",

        "voice.title": "복제 프리셋",
        "voice.count": "{a} 개",
        "voice.new": "+ 새 음성",
        "voice.import": "오디오 가져오기",
        "voice.inUse": "사용 중",
        "voice.meta": "{a} · 샘플 {b}개",
        "voice.meta1": "{a} · 샘플 1개",
        "voice.edit": "음성 편집",
        "voice.create": "새 음성",
        "voice.name": "이름",
        "voice.desc": "설명 (선택)",
        "voice.lang": "언어",
        "voice.main": "기본 샘플",
        "voice.addSample": "+  샘플 추가",
        "voice.save": "변경 저장",
        "voice.createBtn": "음성 만들기",
        "voice.cancel": "취소",
        "voice.delAsk": "“{a}”을(를) 삭제할까요? 라이브러리의 샘플 {b}개도 함께 삭제됩니다.",
        "voice.applied": "음성 적용됨: {a}",
    },
    "ja": {
        "set.defaultLang": "既定の言語",
        "set.checkAuto": "生成後に自動再生",
        "set.checkKeep": "モデルを読み込んだまま保持（モード切替時のみ VRAM 解放）",
        "set.modelDir": "モデルフォルダを表示",
        "set.aboutBtn": "情報",
        "set.langDone": "表示言語を変更しました",
        "set.busyLang": "生成中です — 終了後に言語を切り替えてください",
        "set.uiLangHint": "表示文言のみ変更されます。合成言語と結果は変わりません",
        "page.about.desc": "バージョン、機能、作者",
        "btn.chooseFile": "ファイルを選択",

        "voice.title": "クローンプリセット",
        "voice.count": "{a} 件",
        "voice.new": "+ 新しい声",
        "voice.import": "音声を取り込む",
        "voice.inUse": "使用中",
        "voice.meta": "{a} · サンプル {b} 件",
        "voice.meta1": "{a} · サンプル 1 件",
        "voice.edit": "声を編集",
        "voice.create": "新しい声",
        "voice.name": "名前",
        "voice.desc": "説明（任意）",
        "voice.lang": "言語",
        "voice.main": "メインサンプル",
        "voice.addSample": "+  サンプル追加",
        "voice.save": "変更を保存",
        "voice.createBtn": "声を作成",
        "voice.cancel": "キャンセル",
        "voice.delAsk": "「{a}」を削除しますか？ライブラリ内のサンプル {b} 件も削除されます。",
        "voice.applied": "適用した声：{a}",
    },
    "ru": {
        "set.defaultLang": "Язык по умолчанию",
        "set.checkAuto": "Автовоспроизведение после создания",
        "set.checkKeep": "Держать модель загруженной (VRAM освобождается при смене режима)",
        "set.modelDir": "Показать папку моделей",
        "set.aboutBtn": "О программе",
        "set.langDone": "Язык интерфейса изменён",
        "set.busyLang": "Идёт синтез — смените язык после его завершения",
        "set.uiLangHint": "Меняется только текст интерфейса; язык синтеза и результат не меняются",
        "page.about.desc": "Версия, возможности и автор",
        "btn.chooseFile": "Выбрать файл",

        "voice.title": "Пресеты клона",
        "voice.count": "{a} шт.",
        "voice.new": "+ Новый голос",
        "voice.import": "Импорт аудио",
        "voice.inUse": "Используется",
        "voice.meta": "{a} · образцов: {b}",
        "voice.meta1": "{a} · 1 образец",
        "voice.edit": "Изменить голос",
        "voice.create": "Новый голос",
        "voice.name": "Название",
        "voice.desc": "Описание (необязательно)",
        "voice.lang": "Язык",
        "voice.main": "Основной образец",
        "voice.addSample": "+  Добавить образец",
        "voice.save": "Сохранить изменения",
        "voice.createBtn": "Создать голос",
        "voice.cancel": "Отмена",
        "voice.delAsk": "Удалить «{a}»? Образцы в библиотеке ({b}) тоже будут удалены.",
        "voice.applied": "Голос применён: {a}",
    },
}
for _c, _d in _EXTRA.items():
    _STR.setdefault(_c, {}).update(_d)

_current = "zh"
_CODES = {code for _disp, code in LANGS}


def set_lang(code: str) -> None:
    global _current
    _current = code if code in _CODES else "zh"


def get_lang() -> str:
    return _current


def _zh_lookup(lang: str, zh: str):
    tbl = _ZH2X.get(lang) or {}
    return tbl.get(zh) or None


def _resolve(zh: str) -> str:
    """原文查表：目标语言 → 英文 → 原文（绝不让中文直接跳进外文界面）。"""
    for lang in (_current, "en"):
        if lang == "zh":
            continue
        hit = _zh_lookup(lang, zh)
        if hit:
            return hit
    return zh


def t(key: str, zh: str | None = None, **kw) -> str:
    """取当前语言文案。

    两种写法都支持：
      t("中文原文")             —— 原文即键，查「原文 → 译文」表
      t("nav.design", "声音设计") —— 旧写法，先查 key 表，缺项再按原文查，最后回退原文
    """
    raw = key if zh is None else zh
    if _current == "zh":
        text = raw
    else:
        text = None
        if zh is not None:
            text = _STR.get(_current, {}).get(key)
        if not text:
            text = _resolve(raw)
    if kw:
        try:
            return text.format(**kw)
        except Exception:
            return text
    return text


def tdata(v: str) -> str:
    """显示内部数据值（模式名 / 状态名，中文存储）时用：等价 t(v)。"""
    return t(v) if v else v


def meta_line(text: str) -> str:
    """重排「声音设计 · 默认音色 · 自动 · 47 字」这类中文数据串。

    内部数据保持中文，只在显示时按「 · 」分段翻译，数字 + 字单独处理。
    """
    if not text or _current == "zh":
        return text
    import re as _re
    out = []
    for part in text.split(" · "):
        m = _re.match(r"^(\d+)\s*字$", part)
        if m:
            out.append(t("{a} 字", a=m.group(1)))
            continue
        m2 = _re.match(r"^已重试\s*(\d+)\s*次$", part)
        if m2:
            out.append(t("已重试 {a} 次", a=m2.group(1)))
            continue
        out.append(t(part))
    return " · ".join(out)


def font_family() -> str:
    for name in FONTS.get(_current, FONTS["zh"]):
        from PySide6.QtGui import QFontDatabase
        if name in QFontDatabase.families():
            return name
    return FONTS["zh"][0]
