import argparse
import io
import os
import sys
from email.message import EmailMessage
from typing import Any, Dict, List
from unittest.mock import patch as mock_patch

import pytest

import b4
import b4.command
import b4.mbox


@pytest.mark.parametrize(
    'mboxf, shazamargs, compareargs, compareout, b4cfg',
    [
        (
            'shazam-git1-just-series',
            [],
            ['log', '--format=%ae%n%ce%n%s%n%b---', 'HEAD~4..'],
            'shazam-git1-just-series-defaults',
            {},
        ),
        (
            'shazam-git1-just-series',
            ['-H'],
            ['log', '--format=%ae%n%ce%n%s%n%b---', 'HEAD..FETCH_HEAD'],
            'shazam-git1-just-series-defaults',
            {},
        ),
        (
            'shazam-git1-just-series',
            ['-M'],
            ['log', '--format=%ae%n%ce%n%s%n%b---', 'HEAD^..'],
            'shazam-git1-just-series-merged',
            {},
        ),
        # -L: linear history (no merge commit), same commits as a plain apply
        (
            'shazam-git1-just-series',
            ['-L'],
            ['log', '--format=%ae%n%ce%n%s%n%b---', 'HEAD~4..'],
            'shazam-git1-just-series-defaults',
            {},
        ),
        # --add-link: Link: trailers are appended to each patch
        (
            'shazam-git1-just-series',
            ['--add-link'],
            ['log', '--format=%ae%n%ce%n%s%n%b---', 'HEAD~4..'],
            'shazam-git1-just-series-addlink',
            {},
        ),
        # --add-link with pre-existing Link: in patch bodies: no duplicates
        (
            'shazam-git1-with-link',
            ['--add-link'],
            ['log', '--format=%ae%n%ce%n%s%n%b---', 'HEAD~4..'],
            'shazam-git1-just-series-addlink',
            {},
        ),
    ],
)
def test_shazam(
    sampledir: str,
    gitdir: str,
    mboxf: str,
    shazamargs: List[str],
    compareargs: List[str],
    compareout: str,
    b4cfg: Dict[str, Any],
) -> None:
    b4.MAIN_CONFIG.update(b4cfg)
    mfile = os.path.join(sampledir, f'{mboxf}.mbox')
    cfile = os.path.join(sampledir, f'{compareout}.verify')
    assert os.path.exists(mfile)
    assert os.path.exists(cfile)
    parser = b4.command.setup_parser()
    shazamargs = [
        '--no-stdin',
        '--no-interactive',
        '--offline-mode',
        'shazam',
        '-m',
        mfile,
    ] + shazamargs
    cmdargs = parser.parse_args(shazamargs)
    with pytest.raises(SystemExit) as e:
        b4.mbox.main(cmdargs)
        assert e.value.code == 0
    out, logstr = b4.git_run_command(None, compareargs)
    assert out == 0
    with open(cfile, 'r') as fh:
        cstr = fh.read()
    assert logstr == cstr


def _shazam_parse(mfile: str, *extra: str) -> argparse.Namespace:
    parser = b4.command.setup_parser()
    return parser.parse_args(
        [
            '--no-stdin',
            '--no-interactive',
            '--offline-mode',
            'shazam',
            '-m',
            mfile,
            *extra,
        ]
    )


def _commit_lipsum_edit(lineno: int, newline: str) -> None:
    with open('lipsum.txt') as fh:
        lines = fh.readlines()
    lines[lineno - 1] = newline
    with open('lipsum.txt', 'w') as fh:
        fh.writelines(lines)
    ecode, _ = b4.git_run_command(
        None, ['commit', '-aqm', f'Local edit to lipsum line {lineno}']
    )
    assert ecode == 0


def test_shazam_plain_fails_after_local_edit(sampledir: str, gitdir: str) -> None:
    """Plain shazam cannot apply the series once a context line is edited.

    Guards the -L three-way tests below: their fixture really is one where
    applying directly fails.
    """
    # Rewrite a context line of the third patch (4th line of lipsum.txt)
    _commit_lipsum_edit(
        4, 'aliquet gravida, edited locally, tempor ultricies urna magna non\n'
    )
    mfile = os.path.join(sampledir, 'shazam-git1-just-series.mbox')
    with pytest.raises(SystemExit) as e:
        b4.mbox.main(_shazam_parse(mfile))
    assert e.value.code != 0


def test_shazam_linear_threeway(sampledir: str, gitdir: str) -> None:
    """-L lands a series that no longer applies cleanly as linear commits."""
    # Rewrite a context line of the third patch: plain "git am" fails, but
    # the edit does not overlap the patched lines, so the three-way path
    # (apply at the series base, then cherry-pick) merges both sides.
    _commit_lipsum_edit(
        4, 'aliquet gravida, edited locally, tempor ultricies urna magna non\n'
    )
    mfile = os.path.join(sampledir, 'shazam-git1-just-series.mbox')
    with pytest.raises(SystemExit) as e:
        b4.mbox.main(_shazam_parse(mfile, '-L'))
    assert e.value.code == 0

    # The series landed with the original per-commit messages
    ecode, logstr = b4.git_run_command(
        None, ['log', '--format=%ae%n%ce%n%s%n%b---', 'HEAD~4..']
    )
    assert ecode == 0
    with open(os.path.join(sampledir, 'shazam-git1-just-series-defaults.verify')) as fh:
        assert logstr == fh.read()

    # ... and without a merge commit
    ecode, merges = b4.git_run_command(None, ['rev-list', '--merges', 'HEAD~4..'])
    assert ecode == 0
    assert not merges.strip()

    # The local edit survived the merge
    with open('lipsum.txt') as fh:
        assert fh.readlines()[3] == (
            'aliquet gravida, edited locally, tempor ultricies urna magna non\n'
        )


def test_shazam_linear_conflict_stops_for_resolution(
    sampledir: str, gitdir: str
) -> None:
    """-L leaves a genuine conflict in the standard cherry-pick state."""
    # Rewrite a line the third patch also changes: both sides disagree
    _commit_lipsum_edit(
        7,
        'primis in faucibus. Locally rewritten cursus sed metus interdum aliquet. Ut non\n',
    )
    mfile = os.path.join(sampledir, 'shazam-git1-just-series.mbox')
    with pytest.raises(SystemExit) as e:
        b4.mbox.main(_shazam_parse(mfile, '-L'))
    assert e.value.code != 0
    # The cherry-pick is parked for the user to finish with --continue
    ecode, _ = b4.git_run_command(None, ['rev-parse', '--verify', 'CHERRY_PICK_HEAD'])
    assert ecode == 0


def test_shazam_link_sob_and_add_trailer(sampledir: str, gitdir: str) -> None:
    """--link-sob/--add-trailer reach the commit bodies via b4 shazam."""
    mfile = os.path.join(sampledir, 'shazam-git1-just-series.mbox')
    with pytest.raises(SystemExit) as e:
        b4.mbox.main(
            _shazam_parse(mfile, '--link-sob', '--add-trailer', 'Bug: 135791357')
        )
    assert e.value.code == 0
    ecode, body = b4.git_run_command(None, ['log', '--format=%b', '-1'])
    assert ecode == 0
    assert body == (
        'Life imitatus artem.\n'
        '\n'
        'Signed-off-by: Konstantin Ryabitsev <konstantin@linuxfoundation.org>\n'
        '\n'
        'Bug: 135791357\n'
        'Link: https://patch.msgid.link/20221025-test1-v1-4-e4f28f57990c@linuxfoundation.org\n'
        'Signed-off-by: Test Override <test-override@example.com>\n'
        '\n'
    )


def test_shazam_merge_stdin_at_eof(
    sampledir: str, gitdir: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # bug bdb9c9b: with the mbox piped in, stdin is at EOF (and not a tty)
    # by the time the -M merge confirmation prompt runs; shazam must fall
    # back to non-interactive behaviour instead of dying with EOFError
    mfile = os.path.join(sampledir, 'shazam-git1-just-series.mbox')
    cfile = os.path.join(sampledir, 'shazam-git1-just-series-merged.verify')
    assert os.path.exists(mfile)
    assert os.path.exists(cfile)
    parser = b4.command.setup_parser()
    cmdargs = parser.parse_args(
        ['--no-stdin', '--offline-mode', 'shazam', '-m', mfile, '-M']
    )
    monkeypatch.setattr(sys, 'stdin', io.StringIO(''))
    with pytest.raises(SystemExit) as e:
        b4.mbox.main(cmdargs)
    assert e.value.code == 0
    out, logstr = b4.git_run_command(
        None, ['log', '--format=%ae%n%ce%n%s%n%b---', 'HEAD^..']
    )
    assert out == 0
    with open(cfile, 'r') as fh:
        cstr = fh.read()
    assert logstr == cstr


def _make_msg(
    subject: str, from_addr: str, date: str, body: str = '', msgid: str = ''
) -> EmailMessage:
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = from_addr
    msg['Date'] = date
    msg['Message-Id'] = msgid or f'<{abs(hash(subject + date))}@example.com>'
    msg.set_payload(body)
    return msg


def test_get_extra_series_rejects_prerequisite_change_id() -> None:
    """Series listing a change-id as prerequisite must not be
    treated as newer revisions of that series."""
    change_id = '20251231-test-fix-abc123def456'

    # Original v1 patch with its own change-id
    original = _make_msg(
        '[PATCH] foo: fix bar syntax',
        'Author <author@example.com>',
        'Wed, 31 Dec 2025 10:00:00 +0000',
        body=(
            'Fix bar.\n\n'
            'Signed-off-by: Author <author@example.com>\n'
            f'change-id: {change_id}\n'
        ),
        msgid='<original-v1@example.com>',
    )

    # Unrelated v2 series that lists the change-id as a prerequisite
    unrelated_cover = _make_msg(
        '[PATCH v2 0/3] baz: add new feature',
        'Other <other@example.com>',
        'Mon, 05 Jan 2026 10:00:00 +0000',
        body=(
            'This series adds a new feature.\n\n'
            'change-id: 20260105-baz-feature-xyz789\n'
            f'prerequisite-change-id: {change_id}:v1\n'
        ),
        msgid='<unrelated-v2-cover@example.com>',
    )
    unrelated_patches = [
        _make_msg(
            f'[PATCH v2 {i}/3] baz: add feature part {i}',
            'Other <other@example.com>',
            'Mon, 05 Jan 2026 10:00:00 +0000',
            body=f'Part {i}.\n\nSigned-off-by: Other <other@example.com>\n',
            msgid=f'<unrelated-v2-{i}@example.com>',
        )
        for i in range(1, 4)
    ]

    search_results = [unrelated_cover] + unrelated_patches

    with mock_patch('b4.get_pi_search_results', return_value=search_results):
        result = b4.mbox.get_extra_series([original], direction=1)

    # Should only contain the original message
    result_msgids = {b4.LoreMessage.get_clean_msgid(m) for m in result}
    assert 'original-v1@example.com' in result_msgids
    assert 'unrelated-v2-cover@example.com' not in result_msgids
    assert len(result) == 1


def test_get_extra_series_accepts_matching_change_id() -> None:
    """Legitimate newer revisions with the same change-id must be included."""
    change_id = '20251231-test-fix-abc123def456'

    # Original v1 patch
    original = _make_msg(
        '[PATCH] foo: fix bar syntax',
        'Author <author@example.com>',
        'Wed, 31 Dec 2025 10:00:00 +0000',
        body=(
            'Fix bar.\n\n'
            'Signed-off-by: Author <author@example.com>\n'
            f'change-id: {change_id}\n'
        ),
        msgid='<original-v1@example.com>',
    )

    # Legitimate v2 with the same change-id
    v2_cover = _make_msg(
        '[PATCH v2 0/2] foo: fix bar syntax',
        'Author <author@example.com>',
        'Fri, 03 Jan 2026 10:00:00 +0000',
        body=(f'v2: split into two patches.\n\nchange-id: {change_id}\n'),
        msgid='<v2-cover@example.com>',
    )
    v2_patches = [
        _make_msg(
            f'[PATCH v2 {i}/2] foo: fix bar part {i}',
            'Author <author@example.com>',
            'Fri, 03 Jan 2026 10:00:00 +0000',
            body=f'Part {i}.\n\nSigned-off-by: Author <author@example.com>\n',
            msgid=f'<v2-{i}@example.com>',
        )
        for i in range(1, 3)
    ]

    search_results = [v2_cover] + v2_patches

    with mock_patch('b4.get_pi_search_results', return_value=search_results):
        result = b4.mbox.get_extra_series([original], direction=1)

    # Should contain the original plus the v2 series
    result_msgids = {b4.LoreMessage.get_clean_msgid(m) for m in result}
    assert 'original-v1@example.com' in result_msgids
    assert 'v2-cover@example.com' in result_msgids
    assert 'v2-1@example.com' in result_msgids
    assert 'v2-2@example.com' in result_msgids
    assert len(result) == 4
