-- Query 2: overall average per customer plus average and count of NY sales.
select g.cust, g.avg_quant, ny.avg_ny as "1_avg_quant", coalesce(ny.count_ny, 0) as "1_count_quant"
from (select cust, avg(quant) as avg_quant from sales group by cust) g
left join (select cust, avg(quant) as avg_ny, count(quant) as count_ny
           from sales where state = 'NY' group by cust) ny on ny.cust = g.cust
order by g.cust;
