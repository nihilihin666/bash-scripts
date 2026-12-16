"""Report publication with a fixture instead of live diagnostics."""
from support import ScriptTest


class ReportTests(ScriptTest):
    def test_publish_errors_preserve_previous_report_and_fail(self):
        directory = self.home / 'bash-scripts-output'
        directory.mkdir()
        output = directory / 'system-info.txt'
        output.write_text('previous')
        for mode in ('generate', 'writer', 'chmod', 'replace', 'ok'):
            with self.subTest(mode=mode):
                result = self.bash('system-info.sh', '''
mode=$1
detect_pkg_manager() { echo mock; }
need_sudo_prefix() { :; }
install_missing_tools() { :; }
collect_common_command_output() { :; }
print_console_min() { :; }
generate_report() { echo report; [[ $mode != generate ]]; }
if [[ $mode == writer ]]; then cat() { return 7; }; fi
if [[ $mode == chmod ]]; then chmod() { return 7; }; fi
if [[ $mode == replace ]]; then mv() { return 7; }; fi
main --print-all --min
''', mode, expected=0 if mode == 'ok' else 1)
                self.assertEqual('Written:' in result.stdout, mode == 'ok')
                self.assertEqual(output.read_text(), 'report\n' if mode == 'ok' else 'previous')
                self.assertEqual(list(directory.iterdir()), [output])
