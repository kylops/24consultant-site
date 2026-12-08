{{--
  Page layout for the new portal pages: the frame (menu, top bar, languages) comes from the Python portal
  through App\Support\Shell, so old and new pages look identical. Pages set:
    @section('title', __('...'))   and   @section('ep', 'old_endpoint_name')  (highlights the right menu item)
--}}
@php([$__top, $__bottom] = \App\Support\Shell::parts(request(), trim($__env->yieldContent('ep')), trim($__env->yieldContent('title'))))
{!! $__top !!}
@if (session('flash'))<div class="flash">{{ session('flash') }}</div>@endif
@yield('body')
{!! $__bottom !!}
