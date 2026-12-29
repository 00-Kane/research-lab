# Пошаговое руководство

Для рабочего проекта начните с [короткого поиска по опыту](navigation.md). Ниже разобран полный цикл на учебной базе.

Откройте PowerShell в корне Research Lab. В примере отдельная база, владелец `owner` и исполнитель `anna`. При повторном прохождении задайте новый путь `$db` и новые имена архивов. Команда `new` не стирает прежний проект.

## От источника до контрпримера

```powershell
$db = ".demo/manual/lab.sqlite"
python lab.py --db $db new archive "Как искать заголовки с ё?"
python lab.py --json scan examples "casefold нормализация"
python lab.py --db $db find "замена ё"
python lab.py --db $db -a anna add examples/source.json --attach examples/search_pair.py
python lab.py --db $db -a anna add examples/idea.json
python lab.py --db $db -a anna add examples/plan.json --runner examples/search_pair.py --dry-run
python lab.py --db $db -a anna add examples/plan.json --runner examples/search_pair.py
python lab.py --db $db -a anna claim p1
python lab.py --db $db -a anna run p1 examples/search_pair.py --timeout 10
python lab.py --db $db show p1
```

Ожидаются 2 верных сравнения у базы и 6 у кандидата. Сверьте свидетельство и перечни ошибок с [примером заключения](../examples/conclusion.json). При других результатах составьте свой JSON. Журнал не умеет проверить, что текст соответствует измерениям.

```powershell
python lab.py --db $db -a anna add examples/conclusion.json
python lab.py --db $db -a owner decide p1 defer "Пока только пилот"
python lab.py --db $db -a anna add examples/retest.json --runner examples/search_pair.py
python lab.py --db $db -a anna claim p2
python lab.py --db $db -a anna run p2 examples/search_pair.py --timeout 10
python lab.py --db $db brief
```

Теперь ожидаем 5 → 2. У базы одна ошибка, у кандидата четыре ложных совпадения. Это контрпример к обобщению первого опыта. Первый результат остаётся в истории.

```powershell
python lab.py --db $db -a anna add examples/retest-conclusion.json
python lab.py --db $db -a owner decide p2 reject "Для этих ключей ложные совпадения недопустимы"
python lab.py --db $db find "словарь"
python lab.py --db $db report
python lab.py --db $db verify
```

Для третьей проверки запустите `python demo.py`. Команда проходит весь путь в отдельной папке. Файл `examples/lesson.json` ссылается на три завершённых опыта этого сценария.

## Продуктовое исследование без скрипта

Добавим второй проект. Теперь для работы с одним из проектов нужен `-p`.

```powershell
python lab.py --db $db new orders "Как передавать заказы между сменами?"
python lab.py --db $db -p orders -a vera add examples/product.json
python lab.py --db $db -p orders -a vera claim handover
python lab.py --db $db -p orders -a vera note handover "Есть маршрут A" "Проверить наличие B"
python lab.py --db $db -p orders -a vera add examples/product-result.json
python lab.py --db $db -p orders show handover
python lab.py --db $db -p orders -a vera add examples/product-conclusion.json
python lab.py --db $db -p orders brief
```

При пропуске маршрута B журнал покажет неопределённый результат. Полный ввод по качественной рубрике показан в [product-complete.json](../examples/product-complete.json). Это альтернативный сценарий для чистого проекта с тем же шаблоном плана. В уже измеренный опыт нельзя внести второй результат.

## Роли и передача

Перед каждым действием укажите общие параметры. Например, `python lab.py --db $db -p orders -a vera` и затем одна команда из таблицы. Для чтения `-a` можно опустить. Роль — договорённость команды, имена не защищены паролями.

| Задача | Команда |
|---|---|
| Найти похожее | `find "ключевые слова"`, `find --all "проверка гипотез"` |
| Осмотреть разрешённую папку | `scan "C:\Материалы" "очередь queue"` |
| Источники и история записи | `show ID` |
| Последние действия проекта | `log --limit 30` |
| Взять свободный план | `claim ID` |
| Сохранить прогресс | `note ID "факт" "дальше"` |
| Освободить план до измерения | `release ID "причина передачи"` |
| Принять работу от остановившегося исполнителя | `takeover ID "почему прежний исполнитель не продолжает"` |
| Отменить ещё не измеренный план | `cancel ID "причина"` |
| Проверить чужой вывод | `review ID challenge "почему не согласен"` |
| Записать решение владельца | `decide ID defer "что нужно уточнить"` |
| Отозвать ошибочное измерение или вывод | `withdraw ID "причина"` |
| Сформировать краткую передачу | `brief --limit 3`, лимит действует на группу |
| Обновить локальный отчёт | `report` или `report --out .demo/orders.html` |

Если процесс оборвался при `run`, проверьте, что он действительно завершился. Текущий исполнитель может записать `{"kind":"observe","plan":"p1","status":"failed","evidence":"Процесс прерван, итог не получен"}` через `add` и подготовить заключение. Если исполнитель выбыл, другой участник после согласования использует `takeover`. При незавершённом запуске право на позднюю запись у прежнего процесса пропадает. При готовом измерении новый исполнитель продолжает с заключения. Журнал сам не останавливает процессы.

## Архив и восстановление

```powershell
python lab.py --db $db verify
python lab.py --db $db export .demo/archive-copy.json
python lab.py --db .demo/recovered.sqlite restore .demo/archive-copy.json
python lab.py --db .demo/recovered.sqlite verify
python lab.py --db .demo/recovered.sqlite -p archive brief
```

Обе команды `verify` должны вернуть одинаковые номер и SHA-256. В архиве **все проекты**, вложения, исходники закреплённых запусков и журналы вывода. Экспорт, извлечение файла и восстановление требуют новых путей. Каталог для экспорта должен существовать. Для извлечения вложения используйте номер события из `log` или `show`. Команда `python lab.py --db $db extract 2 .demo/source-copy.py` извлекает копию источника. Для события `start` вернётся скрипт, для автоматического `observe` — JSON журнала запуска.

Не редактируйте SQLite и не синхронизируйте рабочую базу как общий файл между компьютерами. При сбое проверки сохраните исходные файлы без изменений, восстановите последний исправный архив в отдельную папку и сопоставьте последние номера. Потерянные после архива записи автоматически не появятся.
