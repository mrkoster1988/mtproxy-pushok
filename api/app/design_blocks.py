"""Server-side appearance controls for the MTProxy Mini App.

Stored outside the git checkout so updates do not reset administrator choices.
"""
import json
import os
import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator


FILE = Path('/var/lib/mtproxy-pushok/control/design-blocks.json')


class DesignBlocks(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    team_count_enabled: bool = Field(default=True, strict=True)
    vpn_announcement_enabled: bool = Field(default=False, strict=True)
    vpn_announcement_text: str = Field(default='', max_length=600)

    @model_validator(mode='after')
    def announcement_needs_text(self):
        if self.vpn_announcement_enabled and not self.vpn_announcement_text:
            raise ValueError('vpn_announcement_text_required')
        return self


def read():
    try:
        return DesignBlocks.model_validate_json(FILE.read_text(encoding='utf-8')).model_dump()
    except (OSError, ValueError):
        return DesignBlocks().model_dump()


def save(data: DesignBlocks):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=FILE.parent, prefix='design-blocks-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data.model_dump(), stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, FILE)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    return data.model_dump()
