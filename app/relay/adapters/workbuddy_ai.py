"""International WorkBuddy AI: separate identity, shared JSONL protocol."""
from pathlib import Path

from .. import archive
from ..locations import resolve_home
from ..messages import text as message_text
from ..paths import compressed_workspace_name
from .workbuddy import WorkBuddyAdapter


class WorkBuddyAIAdapter(WorkBuddyAdapter):
    name = 'workbuddy_ai'
    label = 'WorkBuddy AI (International)'
    read_note = message_text('msg.workbuddy_ai_file_support')

    def __init__(self, home=None, clean=True):
        root = Path(resolve_home(self.name, home))
        # The desktop can keep transcripts at the device root while user-*
        # contains only identity/memory files. Never let that hide its store.
        desktop_store = (root / 'projects').is_dir() or (root / 'workbuddy.db').is_file()
        if not desktop_store:
            scopes = sorted(path for path in root.glob('user-*') if path.is_dir())
            if any(archive.is_link(path) for path in scopes):
                raise ValueError(message_text('err.only_regular_files_can_be_packaged_symbolic_links_are_excluded'))
            if len(scopes) > 1:
                raise ValueError(message_text('err.workbuddy_ai_select_account_directory'))
            if scopes:
                root = scopes[0]
        super().__init__(home=str(root), clean=clean)

    def project_dir_for(self, cwd):
        return compressed_workspace_name(cwd)
