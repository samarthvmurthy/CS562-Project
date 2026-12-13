-- Query 7: month total as a share of the product's 2017 total.
select m.prod, m.month, m.total as "1_sum_quant", y.total as "2_sum_quant",
       m.total::numeric / y.total as share
from (select prod, month, sum(quant) as total from sales where year = 2017 group by prod, month) m
join (select prod, sum(quant) as total from sales where year = 2017 group by prod) y
  on y.prod = m.prod
order by m.prod, m.month;
