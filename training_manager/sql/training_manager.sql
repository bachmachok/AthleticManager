/* ============================================
   1. БАЗОВІ SQL-ЗАПИТИ ДЛЯ ПРОЄКТУ Training Manager
   Таблиці Django:
     - dashboard_attemptcategory        (категорії спроб)
     - dashboard_attemptvideo           (відео спроб)
     - dashboard_attemptvideoannotation (анотації до відео)
     - dashboard_otpcode                (одноразові коди)
   ============================================ */

-- 1.1. Усі категорії поточного користувача
SELECT id,
       owner_id,
       attempt_type,
       place,
       date,
       rank
FROM dashboard_attemptcategory
WHERE owner_id = :user_id
ORDER BY date DESC, place;

-- 1.2. Відео в одній категорії з основною інформацією
SELECT v.id,
       v.owner_id,
       v.category_id,
       v.video,
       v.event_type,
       v.result,
       v.attempt_number,
       v.place       AS place_in_protocol,
       v.time,
       v.created_at,
       v.updated_at
FROM dashboard_attemptvideo AS v
WHERE v.category_id = :category_id
ORDER BY v.attempt_number;

-- 1.3. Список ЗМАГАЛЬНИХ категорій з кількістю відео
SELECT c.id,
       c.owner_id,
       c.place,
       c.date,
       c.rank,
       COUNT(v.id) AS videos_count
FROM dashboard_attemptcategory AS c
LEFT JOIN dashboard_attemptvideo AS v
    ON v.category_id = c.id
WHERE c.attempt_type = 'competition'
GROUP BY c.id, c.owner_id, c.place, c.date, c.rank
ORDER BY c.date DESC;

-- 1.4. Додавання нової ТРЕНУВАЛЬНОЇ категорії
INSERT INTO dashboard_attemptcategory (owner_id, attempt_type, place, date, rank)
VALUES (:owner_id, 'training', 'Стадіон "Локомотив"', DATE('2025-05-01'), NULL);

-- 1.5. Додавання відео для існуючої категорії
INSERT INTO dashboard_attemptvideo
    (owner_id, category_id, video, event_type, result,
     attempt_number, place, time, created_at, updated_at)
VALUES
    (:owner_id, :category_id, 'attempt_videos/throw1.mp4',
     'throw', '15.90', 1, 5, '11:00:00', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP);

-- 1.6. Оновлення результату та місця в протоколі для конкретного відео
UPDATE dashboard_attemptvideo
SET result     = '16.35',
    place      = 2,
    updated_at = CURRENT_TIMESTAMP
WHERE id = :video_id;

-- 1.7. Видалення відео та його анотацій
DELETE FROM dashboard_attemptvideoannotation
WHERE video_id = :video_id;

DELETE FROM dashboard_attemptvideo
WHERE id = :video_id;


/* ============================================
   2. ПРИКЛАДИ ТРАНЗАКЦІЙ
   (відповідають транзакціям у Django-в’юхах)
   ============================================ */

-- 2.1. Транзакція №1:
-- Перенесення ОДНОГО відео з однієї категорії в іншу
BEGIN TRANSACTION;

    UPDATE dashboard_attemptvideo
    SET category_id = :target_category_id,
        updated_at  = CURRENT_TIMESTAMP
    WHERE id = :video_id;

COMMIT;


-- 2.2. Транзакція №2:
-- Видалення категорії разом з усіма її відео та анотаціями
BEGIN TRANSACTION;

    -- Спочатку видаляємо анотації всіх відео цієї категорії
    DELETE FROM dashboard_attemptvideoannotation
    WHERE video_id IN (
        SELECT id
        FROM dashboard_attemptvideo
        WHERE category_id = :category_id
    );

    -- Потім видаляємо відео цієї категорії
    DELETE FROM dashboard_attemptvideo
    WHERE category_id = :category_id;

    -- Нарешті видаляємо саму категорію
    DELETE FROM dashboard_attemptcategory
    WHERE id = :category_id;

COMMIT;


-- 2.3. Транзакція №3:
-- Додавання нового відео до існуючої категорії в одній транзакції
BEGIN TRANSACTION;

    INSERT INTO dashboard_attemptvideo
        (owner_id, category_id, video, event_type, result,
         attempt_number, place, time, created_at, updated_at)
    VALUES
        (:owner_id, :category_id, :video_path,
         :event_type, :result,
         :attempt_number, :place_in_protocol,
         :time_value, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP);

COMMIT;


/* ============================================
   3. ПРИКЛАДИ ТРИГЕРІВ
   (аналог логіки, яку ми реалізували через Django signals)
   ============================================ */

-- 3.1. Тригер №1:
-- Після ДОДАВАННЯ відео перерахувати rank категорії
-- (rank = мінімальне place серед усіх відео цієї категорії)
CREATE TRIGGER trg_update_category_rank_after_insert
AFTER INSERT ON dashboard_attemptvideo
FOR EACH ROW
BEGIN
    UPDATE dashboard_attemptcategory
    SET rank = (
        SELECT MIN(place)
        FROM dashboard_attemptvideo
        WHERE category_id = NEW.category_id
          AND place IS NOT NULL
    )
    WHERE id = NEW.category_id;
END;


-- 3.2. Тригер №2:
-- Після ОНОВЛЕННЯ відео (наприклад, зміна place) перерахувати rank
CREATE TRIGGER trg_update_category_rank_after_update
AFTER UPDATE OF place ON dashboard_attemptvideo
FOR EACH ROW
BEGIN
    UPDATE dashboard_attemptcategory
    SET rank = (
        SELECT MIN(place)
        FROM dashboard_attemptvideo
        WHERE category_id = NEW.category_id
          AND place IS NOT NULL
    )
    WHERE id = NEW.category_id;
END;


-- 3.3. Тригер №3:
-- Після ВИДАЛЕННЯ відео теж перерахувати rank відповідної категорії
CREATE TRIGGER trg_update_category_rank_after_delete
AFTER DELETE ON dashboard_attemptvideo
FOR EACH ROW
BEGIN
    UPDATE dashboard_attemptcategory
    SET rank = (
        SELECT MIN(place)
        FROM dashboard_attemptvideo
        WHERE category_id = OLD.category_id
          AND place IS NOT NULL
    )
    WHERE id = OLD.category_id;
END;
