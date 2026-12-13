-- Query 6: average of the months before and after, per product and month of 2016.
select g.prod, g.month,
       (select avg(s.quant) from sales s
         where s.year = 2016 and s.prod = g.prod and s.month < g.month) as "1_avg_quant",
       (select avg(s.quant) from sales s
         where s.year = 2016 and s.prod = g.prod and s.month > g.month) as "2_avg_quant"
from (select distinct prod, month from sales where year = 2016) g
order by g.prod, g.month;
