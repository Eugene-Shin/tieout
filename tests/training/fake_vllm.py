"""별도 프로세스(spawn)에서 도는 가짜 vLLM. 테스트 모듈과 달리 무거운 패키지를 가져오지 않는다."""

import os
from multiprocessing.connection import Connection

from training.rollout import Options


def serve(connection: Connection, options: Options) -> None:
    """memory로 동작을 고른다. 0.0: 답 없이 끝남, 0.7: 멈춤, 0.9: 오류, 그 밖: 정상."""
    if options.memory == 0.0:
        return
    if options.memory == 0.7:
        connection.recv()
        return
    if options.memory == 0.9:
        connection.send(("error", "올리기 실패"))
        return
    connection.send(("ready", {"memory": options.memory}))
    while (request := connection.recv()) is not None:
        prompts, n, _, adapter = request
        reply = [os.getpid(), *options.stop_ids, adapter]
        connection.send(("answers", [[(reply, [-1.0])] * n for _ in prompts]))
