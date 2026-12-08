<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

/**
 * A person who can sign in (portal_master.users, shared with the Python portal).
 * Sign-in itself is still handled by the Python portal; this model is for reading names, roles and languages.
 */
class User extends Model
{
    protected $connection = 'master';

    protected $table = 'users';

    public $timestamps = false;

    protected $hidden = ['pw_hash', 'setup_token', 'google_sub', 'wechat_key'];

    public function displayName(): string
    {
        return $this->display_name ?: (string) $this->username;
    }
}
