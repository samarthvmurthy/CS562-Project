-- Query 10: NULL aggregates for empty grouping variables.
select g.cust, g.prod, ny.total, ny.biggest, coalesce(ny.cnt, 0), tx.avg_q
from (select distinct cust, prod from sales where year = 2019) g
left join (select cust, prod, sum(quant) as total, max(quant) as biggest, count(quant) as cnt
           from sales where year = 2019 and state = 'NY' and quant > 990 group by cust, prod) ny
       on ny.cust = g.cust and ny.prod = g.prod
left join (select cust, prod, avg(quant) as avg_q
           from sales where year = 2019 and state = 'TX' group by cust, prod) tx
       on tx.cust = g.cust and tx.prod = g.prod
order by g.cust, g.prod;
