-- 모든 화면 위에 배너로 띄울지. 끄면 공지사항 화면에만 보인다.
ALTER TABLE notice ADD COLUMN banner boolean NOT NULL DEFAULT true;
