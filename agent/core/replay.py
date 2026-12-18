"""
LLM Response Recorder & Replay System - Strict Mode.
Records full prompt+response+metadata. Replay fails explicitly on mismatch.
"""
import json
import hashlib
from dataclasses import dataclass, asdict
from typing import Dict, Any, List, Optional
from datetime import datetime


@dataclass
class LLMCallRecord:
    """Single recorded LLM call with full context."""
    call_index: int
    prompt: str
    response: str
    metadata: Dict[str, Any]  # system_prompt_hash, temperature, model, context_length
    timestamp: str


class LLMRecorder:
    """Records LLM calls during normal execution for later replay."""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.responses: List[LLMCallRecord] = []
        self.call_index = 0

    def record(self, prompt: str, response: str, metadata: Dict[str, Any]):
        """Record a prompt/response pair with metadata."""
        # Compute prompt hash for verification
        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()
        metadata = metadata.copy()
        metadata["prompt_hash"] = prompt_hash

        self.responses.append(LLMCallRecord(
            call_index=self.call_index,
            prompt=prompt,
            response=response,
            metadata=metadata,
            timestamp=datetime.utcnow().isoformat() + "Z"
        ))
        self.call_index += 1

    def save(self, path: str):
        """Save to JSONL file."""
        with open(path, 'w') as f:
            for r in self.responses:
                f.write(json.dumps(asdict(r)) + '\n')

    @classmethod
    def load(cls, path: str) -> List[LLMCallRecord]:
        """Load from JSONL file."""
        records = []
        with open(path, 'r') as f:
            for line in f:
                line = line.strip()
                if line:
                    data = json.loads(line)
                    records.append(LLMCallRecord(**data))
        return records


class LLMReplay:
    """
    Strict replay - fails on any prompt mismatch.
    No fuzzy matching, no fallback.
    """

    def __init__(self, replay_file: str):
        self.responses = LLMRecorder.load(replay_file)
        self.index = 0
        self.mismatches: List[Dict] = []

    def call(self, prompt: str, expected_metadata: Dict[str, Any]) -> str:
        """Return recorded response. Fails on mismatch."""
        if self.index >= len(self.responses):
            raise RuntimeError(
                f"REPLAY_EXHAUSTED: {len(self.responses)} recorded calls, "
                f"attempted call {self.index + 1}. No recorded response available."
            )

        recorded = self.responses[self.index]

        # EXACT prompt match required
        if prompt != recorded.prompt:
            mismatch = {
                "call_index": self.index,
                "expected_prompt_hash": recorded.metadata.get("prompt_hash"),
                "actual_prompt_hash": hashlib.sha256(prompt.encode()).hexdigest(),
                "expected_preview": recorded.prompt[:200] + "..." if len(recorded.prompt) > 200 else recorded.prompt,
                "actual_preview": prompt[:200] + "..." if len(prompt) > 200 else prompt,
            }
            self.mismatches.append(mismatch)
            raise RuntimeError(
                f"REPLAY_PROMPT_MISMATCH at call {self.index}: "
                f"Recorded prompt differs from replay prompt."
            )

        # Metadata compatibility check (temperature, model)
        if not self._metadata_compatible(recorded.metadata, expected_metadata):
            raise RuntimeError(
                f"REPLAY_METADATA_MISMATCH at call {self.index}: "
                f"LLM configuration differs from recording."
            )

        self.index += 1
        return recorded.response

    def verify_complete(self) -> bool:
        """Verify all recorded responses were consumed."""
        return self.index == len(self.responses)

    def _metadata_compatible(self, recorded: Dict, current: Dict) -> bool:
        """Check critical metadata matches."""
        # Temperature must match
        if recorded.get("temperature") != current.get("temperature"):
            return False
        # Model must match
        if recorded.get("model") != current.get("model"):
            return False
        return True

    def get_mismatches(self) -> List[Dict]:
        """Get list of mismatches (for debugging)."""
        return self.mismatches


def verify_replay(original_log: str, replay_log: str) -> Dict[str, Any]:
    """Compare original tool-call sequence with replayed sequence."""
    def load_tool_calls(path: str) -> List[Dict]:
        calls = []
        with open(path, 'r') as f:
            for line in f:
                line = line.strip()
                if line:
                    calls.append(json.loads(line))
        return calls

    original_calls = load_tool_calls(original_log)
    replay_calls = load_tool_calls(replay_log)

    if len(original_calls) != len(replay_calls):
        return {
            "success": False,
            "reason": f"TOOL_CALL_COUNT_MISMATCH: original={len(original_calls)}, replay={len(replay_calls)}",
            "details": {"original_count": len(original_calls), "replay_count": len(replay_calls)}
        }

    for i, (orig, replay) in enumerate(zip(original_calls, replay_calls)):
        if orig.get("tool") != replay.get("tool") or orig.get("args") != replay.get("args"):
            return {
                "success": False,
                "reason": f"TOOL_CALL_MISMATCH at index {i}",
                "details": {"original": orig, "replay": replay}
            }

    return {
        "success": True,
        "reason": "IDENTICAL_SEQUENCE",
        "details": {"call_count": len(original_calls)}
    }