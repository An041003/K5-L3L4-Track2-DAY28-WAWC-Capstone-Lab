import json
import os
import re
import time

import pyarrow as pa
from confluent_kafka import Consumer, KafkaException, TopicPartition
from prometheus_client import Counter

TOPICS = {"vin.crm.accounts": "C", "vin.erp.orders": "O", "vin.erp.credit_requests": "R"}
EVENT = pa.schema([("topic", pa.string()), ("partition_id", pa.int32()), ("offset_id", pa.int64()),
                   ("key_id", pa.string()), ("op", pa.string()), ("after_json", pa.string()), ("source_ms", pa.int64())])
INVALID = Counter("day28_pipeline_invalid_envelopes", "CDC records sent to quarantine")


def decode(msg):
    if msg.value() is None:  # Kafka compacted-topic tombstone after a delete envelope
        return None
    key, event = json.loads(msg.key() or "null"), json.loads(msg.value())
    if not isinstance(key, dict) or not isinstance(event, dict):
        raise ValueError("missing key/envelope")
    key_id, op = key.get("id"), event.get("op")
    if not isinstance(key_id, str) or not re.fullmatch(TOPICS[msg.topic()] + r"-[0-9]+", key_id):
        raise ValueError("invalid primary key")
    after = event.get("after")
    if op not in ("r", "c", "u", "d") or (op != "d" and (not isinstance(after, dict) or after.get("id") != key_id)):
        raise ValueError("invalid operation or after.id")
    source = event.get("source") or {}
    stamp = source.get("ts_ms") or event.get("ts_ms")
    if type(stamp) is not int or not 0 <= stamp < 2**63:
        raise ValueError("invalid event timestamp")
    return dict(topic=msg.topic(), partition_id=msg.partition(), offset_id=msg.offset(),
                key_id=key_id, op=op, after_json=json.dumps(after, ensure_ascii=False), source_ms=stamp)


def bronze(lake):
    positions = lake.get("state/kafka.json", {})
    if lake.version("bronze/cdc") >= 0:
        # Recover if the process exited between the Delta append and the cursor write.
        offsets = lake.table("bronze/cdc").to_pyarrow_table(columns=["topic", "partition_id", "offset_id"])
        for row in offsets.group_by(["topic", "partition_id"]).aggregate([("offset_id", "max")]).to_pylist():
            key = f"{row['topic']}/{row['partition_id']}"
            positions[key] = max(positions.get(key, -1), row["offset_id_max"])
    consumer = Consumer({"bootstrap.servers": os.environ["KAFKA_BOOTSTRAP"], "group.id": "day28-delta",
                         "enable.auto.commit": False, "allow.auto.create.topics": False,
                         "auto.offset.reset": "error"})
    rows, consumed = [], 0
    try:
        meta = consumer.list_topics(timeout=10).topics
        assignment, ends = [], {}
        for topic in TOPICS:
            if topic not in meta or meta[topic].error:
                raise RuntimeError(f"CDC topic not ready: {topic}")
            if set(meta[topic].partitions)!={0}:
                raise RuntimeError("Expected one partition for "+topic)
            for partition in meta[topic].partitions:
                tp = TopicPartition(topic, partition)
                low, high = consumer.get_watermark_offsets(tp, timeout=10)
                cursor = f"{topic}/{partition}"
                start = positions.get(cursor, -1) + 1
                if start < low or start > high:
                    raise RuntimeError(f"offset outside retained history: {cursor}")
                if start < high:
                    assignment.append(TopicPartition(topic, partition, start))
                    ends[cursor] = high
        if assignment:
            consumer.assign(assignment)
        deadline = time.monotonic() + 15
        while ends and consumed < 20000 and time.monotonic() < deadline:
            msg = consumer.poll(0.5)
            if msg is None:
                continue
            if msg.error():
                raise KafkaException(msg.error())
            cursor = f"{msg.topic()}/{msg.partition()}"
            if cursor not in ends:
                continue
            try:
                row = decode(msg)
            except (ValueError, TypeError, AttributeError) as error:
                lake.put(f"quarantine/envelopes/{cursor}/{msg.offset()}.json",
                         dict(error=str(error), raw=(msg.value() or b"").decode(errors="replace")))
                INVALID.inc()
            else:
                if row:
                    rows.append(row)
            positions[cursor] = msg.offset()
            consumed += 1
            if msg.offset()+1 >= ends[cursor]:
                del ends[cursor]
    finally:
        consumer.close()
    if rows:
        lake.write("bronze/cdc", pa.Table.from_pylist(rows, schema=EVENT), mode="append")
    if consumed:
        lake.put("state/kafka.json", positions)
    version = lake.version("bronze/cdc")
    finished = (lake.get("manifests/latest.json", {}).get("bronze_version", -1), lake.get("state/rejected-cdc.json"))
    pending = version not in finished
    return dict(changed=pending, rows=len(rows), bronze_version=version)
