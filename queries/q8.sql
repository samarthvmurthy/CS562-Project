-- Query 8: number of sales above the customer's own average.
select g.cust, g.avg_q as avg_quant,
       (select count(s.quant) from sales s where s.cust = g.cust and s.quant > g.avg_q) as "1_count_quant"
from (select cust, avg(quant) as avg_q from sales group by cust) g
order by g.cust;
