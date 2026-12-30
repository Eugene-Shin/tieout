-- 여러 건을 함께 넣었을 때 몇 번째 줄인지. 목록에 적은 순서대로 보인다.
ALTER TABLE request ADD COLUMN line integer NOT NULL DEFAULT 0;
