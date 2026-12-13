-- Query 5: count of NJ sales above the customer's NY average.
select g.cust,
       ny.avg_q as "1_avg_quant",
       (select count(s.quant) from sales s
         where s.cust = g.cust and s.state = 'NJ' and s.quant > ny.avg_q) as "2_count_quant"
from (select distinct cust from sales) g
left join (select cust, avg(quant) as avg_q from sales where state = 'NY' group by cust) ny
       on ny.cust = g.cust
order by g.cust;
