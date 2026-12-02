"""Actual NeMo Tekken counts, kept separate from provider billing totals."""
from functools import lru_cache


@lru_cache(maxsize=1)
def tokenizer():
    from mistral_common.tokens.tokenizers.mistral import MistralTokenizer
    return MistralTokenizer.v3(is_tekken=True)


@lru_cache(maxsize=8)
def fixed_tokens(text: str) -> int:
    return count_tokens(text)


def count_tokens(text: str) -> int:
    return len(tokenizer().instruct_tokenizer.tokenizer.encode(text, bos=False, eos=False))


def message_counts(messages: list[dict], *, repair=False) -> dict:
    system = sum(fixed_tokens(m['content']) for m in messages if m['role'] == 'system')
    user = sum(count_tokens(m['content']) for m in messages if m['role'] == 'user')
    history = sum(count_tokens(m['content']) for m in messages if m['role'] == 'assistant')
    return {'tokenizer': 'mistral-common:NeMo-v3-Tekken', 'system_prompt_tokens': system,
            'property_input_tokens': 0 if repair else user, 'repair_input_tokens': user if repair else 0,
            'history_tokens': history}
