-- Query 3: spec example. Outer joins keep customers with no sales in a state.
select g.cust, x.sum_q as "1_sum_quant", y.sum_q as "2_sum_quant", z.sum_q as "3_sum_quant"
from (select distinct cust from sales) g
left join (select cust, sum(quant) as sum_q, avg(quant) as avg_q from sales where state = 'NY' group by cust) x on x.cust = g.cust
left join (select cust, sum(quant) as sum_q from sales where state = 'NJ' group by cust) y on y.cust = g.cust
left join (select cust, sum(quant) as sum_q, avg(quant) as avg_q from sales where state = 'CT' group by cust) z on z.cust = g.cust
where x.sum_q > 2 * y.sum_q or x.avg_q > z.avg_q
order by g.cust;
