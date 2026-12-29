"""Frozen, invented engineering journal for a navigation comparison.

The query set stays outside the journal. An accepted ID identifies an entry
that actually answers the question, rather than a related proposal or source.
No user data, production results, network calls or retrieval code are used.
"""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import sqlite3

from research.journal import FORMAT, ZERO, Journal, create_schema, seal


# group, question, acceptable targets. Changing this list starts a new benchmark.
_CASES = (
    ("id", "sdk-74", ("sdk-74",)),
    ("id", "ttl-policy-1", ("ttl-policy-1",)),
    ("mechanism", "singleflight после сброса кэша", ("cold-start",)),
    ("mechanism", "Как убрали N+1 при выдаче истории заказов?", ("orders-batch",)),
    ("error", "SQLITE_BUSY на выгрузке", ("export-reader",)),
    ("error", "Почему парсер падает на HTTP 204?", ("empty-body",)),
    ("symptom", "Повторно нажали оплатить и дважды сняли деньги", ("payment-key",)),
    ("symptom", "Между страницами пропадают заказы с одинаковым временем", ("page-gap",)),
    ("symptom", "Почему ночью часы показывают одно время дважды?", ("dst-fold",)),
    ("ambiguity", "Какой ключ нужен при группировке посылок по адресу?", ("delivery-key",)),
    ("ambiguity", "почему очередь операторов растёт после обеда", ("support-shift",)),
    ("ambiguity", "переполнение очереди сообщений брокера", ("broker-limit",)),
    ("negative", "Помогло ли увеличение числа воркеров импорта?", ("import-workers",)),
    ("negative", "Какая оптимизация сжатия ухудшила задержку?", ("small-gzip",)),
    ("lifecycle", "Какой TTL сейчас действует для остатков на складе?", ("ttl-policy-2", "ttl-check-2")),
    ("lifecycle", "Какая проверка отозвана из-за ошибки таймера?", ("clock-revisit",)),
    ("language", "How to resume a download after a broken connection?", ("resume-file",)),
    ("language", "库存同步延迟怎么解决", ("inventory-delay",)),
    ("language", "配送先の郵便番号で先頭のゼロが消える", ("zip-text",)),
    ("language", "भुगतान की रसीद में कर की रकम गलत क्यों थी?", ("tax-receipt",)),
)


# ID, title, observation, interpretation, outcome. Similar subjects are deliberate.
_NOTES = (
    ("sdk-72", "Версия клиента Android", "Сборка попадала в тестовый канал.",
     "Канал задавался профилем сборки.", "observation"),
    ("queue-old", "Импорт очереди операторов", "Список дежурных выгружается в CSV.",
     "Назначение смены происходит на другом шаге.", "observation"),
    ("delivery-key", "Группировка посылок", "Два подъезда одного дома попали в общий рейс.",
     "Ключ составили из адреса, подъезда и окна доставки.", "positive"),
    ("tax-form", "Сумма в отчёте клиента", "Строка с нулевым налогом не попала в итог.",
     "Доработали фильтр пустых значений.", "positive"),
    ("zip-text", "郵便番号を文字列で保存", "配送先の郵便番号を数値に変換すると先頭のゼロが消える。",
     "CSVの列を文字列に指定する。", "positive"),
    ("catalog-timeout", "TTL из карточки каталога", "Текст описания кэшируется на сутки.",
     "Обновляется редко, в отличие от остатков.", "decision"),
    ("payment-key", "Идемпотентность платежа", "Двойное списание при повторной отправке формы оплаты.",
     "Банк обрабатывает один ключ операции только один раз.", "positive"),
    ("resume-file", "Resumable download", "A broken connection left a partial file on disk.",
     "Check the ETag before resuming with a Range request.", "positive"),
    ("calendar", "Настройки времени выгрузки", "Ночью синхронизация стала занимать меньше времени.",
     "Вне часов работы склада доступно больше соединений.", "observation"),
    ("inventory-delay", "库存同步延迟", "批量更新导致库存显示延迟。",
     "改用事件通知，定时核对库存。", "positive"),
    ("empty-body", "Пустой ответ API", "При HTTP 204 парсер JSON выдавал ошибку конца файла.",
     "Клиент пропускает разбор тела при этом коде.", "positive"),
    ("gzip-archive", "Сжатие архива выгрузки", "Большие файлы занимают на 60% меньше места.",
     "Потоковая запись снизила расход памяти.", "positive"),
    ("support-shift", "Очередь операторов после обеда", "С 14 часов растёт число нерешённых обращений.",
     "Пересечение перерывов оставляло на линии одного человека.", "observation"),
    ("import-workers", "Параллельный импорт", "Увеличение числа воркеров с 4 до 12 не ускорило импорт.",
     "Воркеры упираются в общее ограничение диска.", "negative"),
    ("page-gap", "Пропуски на границе страниц", "Разные заказы с одинаковой датой создания теряются при пагинации.",
     "Добавили к метке времени уникальный идентификатор в курсоре.", "positive"),
    ("broker-limit", "Переполнение очереди сообщений", "Брокер сбрасывал сообщения при пиковой нагрузке.",
     "Ввели обратное давление до заполнения буфера.", "positive"),
    ("small-gzip", "Сжатие коротких ответов", "Задержка p95 при включении gzip выросла с 35 до 42 мс.",
     "Накладные расходы превысили экономию трафика.", "negative"),
    ("sdk-74", "Обновление мобильного SDK", "В новой версии изменилась кодировка запроса.",
     "Нужна проверка обратной совместимости.", "open"),
    ("cold-start", "Сброс кэша под нагрузкой", "Сотня чтений одновременно обратилась к источнику.",
     "Singleflight объединил конкурентные запросы для одного ключа.", "positive"),
    ("tax-receipt", "भुगतान की रसीद", "कर की रकम गलत थी।",
     "कुल राशि के बजाय हर पंक्ति को अलग से गोल किया गया था।", "observation"),
    ("dst-fold", "Повтор местного времени", "При осеннем переводе часов одна метка встречается дважды.",
     "Храним момент в UTC, показываем с часовым поясом.", "positive"),
    ("orders-batch", "Запросы для истории заказов", "Для каждой строки выполнялось отдельное чтение статуса.",
     "Пакетный запрос для всех идентификаторов устранил N+1.", "positive"),
    ("export-reader", "Выгрузка SQLite", "Во время долгой записи читатели получали SQLITE_BUSY.",
     "Сократили транзакцию записи и проверили режим WAL.", "positive"),
    ("retry-download", "Interrupted download of shipping labels", "The file must be fetched again.",
     "This service only supports a single full response.", "observation"),
    ("inventory-count", "库存盘点错误", "仓库数量和系统数量不一致。", "重新盘点退货。", "open"),
    ("jp-delivery", "配送先の住所", "配送先に建物名がない。", "住所の入力欄を追加する。", "open"),
    ("hi-invoice", "भुगतान की तारीख", "रसीद पर तारीख नहीं थी।", "समय क्षेत्र की जाँच करें।", "open"),
)


def _records():
    yield dict(kind="project", goal="Учебная система доставки и оплаты")
    for key, title, fact, meaning, outcome in _NOTES:
        yield dict(kind="finding", id=key, title=title, fact=fact, meaning=meaning, outcome=outcome,
                   method=key, date="2026-02-01", ref=f"docs/{key}.md",
                   limits="Вымышленный стенд", next="Сверить при изменении нагрузки.")

    yield dict(kind="source", id="stock-log", ref="docs/stock.md", version="1",
               location="Сценарий 3", domain="Учёт",
               observation="Данные о наличии иногда устаревают до отгрузки.",
               why="Подобрать интервал обновления.")
    yield dict(kind="idea", id="stock-cache", sources=["stock-log"],
               mechanism="Сократить период обновления наличия.",
               transfer="Сравнить остатки с контрольным снимком.",
               risk="Рост нагрузки", hypothesis="Будет меньше расхождений.",
               falsifier="Число расхождений осталось прежним.")
    for i, (plan, seconds) in enumerate((("ttl-check-1", 60), ("ttl-check-2", 10),
                                         ("clock-revisit", 5)), 1):
        extra = {} if i == 1 else dict(retest_of=f"ttl-check-{i-1}", reason="Изменился срок хранения.")
        yield dict(kind="plan", id=plan, idea="stock-cache", method="stock-ttl", baseline="300 секунд",
                   candidate=f"TTL остатков {seconds} секунд", dataset="100 операций", threshold=1,
                   conditions="Один склад", procedure="Сверить после каждого изменения.",
                   metric="Число расхождений", budget="10 минут", split="pilot", direction="min", **extra)
        yield dict(kind="claim", plan=plan)
        yield dict(kind="observe", plan=plan, baseline=18, candidate=12-i,
                   status="ok", evidence="Учебный протокол сверки")
        yield dict(kind="conclude", plan=plan, facts=f"Расхождений стало {12-i}.",
                   explanation="Меньше устаревших записей.", limits="Малая выборка.",
                   next="Проверить нагрузку.", revisit="При смене профиля работы склада.")
        if i == 3:
            yield dict(kind="withdraw", plan=plan, reason="Проверка отозвана из-за ошибки таймера.")
    for i, seconds in ((1, 60), (2, 10)):
        link = {} if i == 1 else dict(supersedes="ttl-policy-1")
        yield dict(kind="lesson", id=f"ttl-policy-{i}", plans=[f"ttl-check-{i}"],
                   claim=f"TTL для остатков на складе — {seconds} секунд.",
                   scope="Стенд склада", caveat="Нет замера стоимости запросов.",
                   revisit="При смене характера нагрузки.", **link)


def build():
    """Return a deterministic, detached journal, project ID and fresh query list."""
    project = "shipping"
    first = datetime(2026, 2, 1, tzinfo=timezone.utc)
    events, head = [], ZERO
    for seq, record in enumerate(_records(), 1):
        event = dict(seq=seq, prev=head, project=project, actor="fixture",
                     at=(first + timedelta(minutes=seq)).isoformat(), record=record)
        head = seal(event)
        events.append(dict(event, hash=head))
    with closing(sqlite3.connect(":memory:")) as db:
        create_schema(db)
        journal = Journal(db)
        journal.import_all(dict(format=FORMAT, head=head, events=events))
    cases = [dict(group=g, query=q, accept=list(ids)) for g, q, ids in _CASES]
    return journal, project, cases
