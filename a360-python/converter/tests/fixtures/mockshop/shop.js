// saucedemo.com과 같은 셀렉터를 가진 로컬 모의 쇼핑몰 (변환기 실행 검증용)
var ITEMS = [
  {id: 1, name: 'Backpack', price: 29.99}, {id: 2, name: 'Bike Light', price: 9.99},
  {id: 3, name: 'Bolt T-Shirt', price: 15.99}, {id: 4, name: 'Fleece Jacket', price: 49.99},
  {id: 5, name: 'Onesie', price: 7.99}, {id: 6, name: 'Red T-Shirt', price: 15.99}];
function cart() { return JSON.parse(sessionStorage.getItem('cart') || '[]'); }
function setCart(c) { sessionStorage.setItem('cart', JSON.stringify(c)); }
function badge() {
  var b = document.querySelector('.shopping_cart_link');
  if (!b) return;
  var n = cart().length;
  b.innerHTML = n ? '<span class="shopping_cart_badge">' + n + '</span>' : '';
}
function sorted(mode) {
  var a = ITEMS.slice();
  if (mode === 'za') a.sort(function (x, y) { return y.name.localeCompare(x.name); });
  else if (mode === 'lohi') a.sort(function (x, y) { return x.price - y.price; });
  else if (mode === 'hilo') a.sort(function (x, y) { return y.price - x.price; });
  else a.sort(function (x, y) { return x.name.localeCompare(y.name); });
  return a;
}
function renderInventory(mode) {
  var list = document.querySelector('.inventory_list');
  list.innerHTML = sorted(mode).map(function (i) {
    return '<div class="inventory_item"><div class="inventory_item_name">' + i.name +
      '</div><div class="inventory_item_price">$' + i.price.toFixed(2) +
      '</div><button data-id="' + i.id + '">Add to cart</button></div>';
  }).join('');
  list.querySelectorAll('button').forEach(function (b) {
    b.addEventListener('click', function () { var c = cart(); c.push(Number(b.dataset.id)); setCart(c); badge(); b.textContent = 'Remove'; });
  });
}
function total() {
  var s = cart().reduce(function (t, id) { return t + ITEMS.filter(function (i) { return i.id === id; })[0].price; }, 0);
  return (s * 1.08).toFixed(2);
}
