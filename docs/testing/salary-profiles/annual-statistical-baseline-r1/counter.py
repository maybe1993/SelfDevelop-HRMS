import unittest
from app.services.payroll_calc import SalaryItem
from app.services.annual_payroll import annual_item
class AnnualStats(unittest.TestCase):
 def test_statistical_item_via_income_code(self):
  income=SalaryItem(code='ANN',name='合成年度款',formula='annual_payment',item_type='income')
  total=SalaryItem(code='TOTAL',name='合成仅统计合计',formula='ANN + base_salary',item_type='statistical')
  self.assertEqual(annual_item([income,total],'annual_payment','income','年度款').code,'ANN')
 def test_statistical_item_via_field(self):
  income=SalaryItem(code='ANN',name='合成年度款',formula='annual_payment',item_type='income')
  total=SalaryItem(code='TOTAL',name='合成仅统计合计',formula='annual_payment + base_salary',item_type='statistical')
  self.assertEqual(annual_item([income,total],'annual_payment','income','年度款').code,'ANN')
unittest.main()
