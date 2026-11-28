"""在服务器运行，确认恢复比较只接受明确等价的类型转换，不掩盖规则变化。"""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('restore_check', Path(__file__).parents[1] / 'scripts/verify-backup-restore.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
normalize = module.canonical_constraint
SOURCE = "CHECK (((action)::text = ANY ((ARRAY['enabled'::character varying, 'stopped'::character varying])::text[])))"
RESTORED = "CHECK (((action)::text = ANY (ARRAY[('enabled'::character varying)::text, ('stopped'::character varying)::text])))"


class RestoreConstraintComparison(unittest.TestCase):
    def test_equivalent_constant_array_cast(self):
        self.assertEqual(normalize(SOURCE), normalize(RESTORED))

    def test_changed_allowed_value_still_differs(self):
        self.assertNotEqual(normalize(SOURCE), normalize(RESTORED.replace("'stopped'", "'paused'")))

    def test_changed_column_still_differs(self):
        self.assertNotEqual(normalize(SOURCE), normalize(RESTORED.replace('(action)', '(status)')))

    def test_changed_target_type_still_differs(self):
        self.assertNotEqual(normalize(SOURCE), normalize(SOURCE.replace('::text[]', '::varchar[]')))

    def test_other_constraint_is_not_rewritten(self):
        value = 'FOREIGN KEY (employee_id) REFERENCES employee(id) ON DELETE RESTRICT'
        self.assertEqual(normalize(value), value)
        self.assertNotEqual(normalize(value), normalize(value.replace('RESTRICT', 'CASCADE')))

    def test_quotes_and_commas_in_literals_are_preserved(self):
        source = "(ARRAY['it''s'::character varying, 'a,b'::character varying])::text[]"
        expected = "ARRAY[('it''s'::character varying)::text, ('a,b'::character varying)::text]"
        self.assertEqual(normalize(source), expected)


if __name__ == '__main__':
    unittest.main()
